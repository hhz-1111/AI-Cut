/**
 * 自动出片的阶段状态机：先进服务端要最新方案（submitMatch 一般命中缓存几秒），
 * 再比对工程时间轴 —— 时间轴已是新方案就复用旧成片，不是就套用最新方案 + 重建字幕 + 渲染。
 */

import { useEffect, useRef, useState } from 'react'
import { ApiError, getProjectPlan, submitMatch } from '../../api/client'
import { startExportJob, type ExportJobResult } from '../../api/clientExport'
import type {
  ApplyPlanResult, ExportSettings, JobState, MatchPlan, ProjectDetail, RenderResult,
} from '../../api/types'
import { DEFAULT_SETTINGS, reusableOutput, savedSettingsOf } from '../editor/exportModel'
import { planMatchesTimeline } from '../editor/planSync'
import { describeError } from '../../lib/errors'
import { pollJob } from '../../lib/job'
import { savePlan, type StoredPlan } from '../../lib/storage'

export type AutoStage = 'analyzing' | 'applying' | 'rendering' | 'done' | 'failed' | 'drift'
/** 这次用的方案从哪来：latest=重新跑分析（多为缓存）、disk=后端最近快照、local=浏览器里的旧方案。 */
export type PlanSource = 'latest' | 'disk' | 'local' | ''

/**
 * 出片 job 的进度分段：写方案 1~30、重建字幕 30~45、渲染 45~98。
 * 过了 45 就切到"渲染中"，界面文案跟着换。
 */
const RENDER_STAGE_PROGRESS = 45

export interface AutoRun {
  stage: AutoStage
  plan: MatchPlan | null
  apply: ApplyPlanResult | null
  render: RenderResult | null
  error: string
  expired: boolean
  elapsedSec: number
  matchProgress: number
  matchMessage: string
  /** 出片 job 当前在干什么（写入方案 / 重建字幕 / 渲染 x/y 帧） */
  stageMessage: string
  /** 成片是之前出好的，这次没 apply 也没 render。 */
  reused: boolean
  planSource: PlanSource
  /** 用的是本地旧方案 / 后端旧快照时的提示。 */
  planNotice: string
  /** 最新方案和当前时间轴对不上：不能直接播旧成片。 */
  drift: boolean
  retry: () => void
  /** 用户主动点「重新出片」：忽略已有成片，从写方案开始重跑。 */
  rerun: () => void
  /** 漂移提示卡上的「套用最新方案并出片」。 */
  applyLatest: () => void
}

interface LoadedPlan {
  plan: MatchPlan
  jobId: string
  source: PlanSource
}

const LOCAL_PLAN_NOTICE = '这次用的是本地旧方案，可能不是最新配镜。'

function uniqueWarnings(groups: string[][]): string[] {
  return [...new Set(groups.flat().filter(Boolean))]
}

export function useAutoRun(
  projectId: string,
  stored: StoredPlan | null,
  project: ProjectDetail | null,
): AutoRun {
  const [stage, setStage] = useState<AutoStage>('analyzing')
  const [plan, setPlan] = useState<MatchPlan | null>(stored?.plan ?? null)
  const [apply, setApply] = useState<ApplyPlanResult | null>(null)
  const [render, setRender] = useState<RenderResult | null>(null)
  const [error, setError] = useState('')
  const [expired, setExpired] = useState(false)
  const [elapsedSec, setElapsedSec] = useState(0)
  const [matchProgress, setMatchProgress] = useState(0)
  const [matchMessage, setMatchMessage] = useState('')
  const [stageMessage, setStageMessage] = useState('')
  const [reused, setReused] = useState(false)
  const [planSource, setPlanSource] = useState<PlanSource>('')
  const [planNotice, setPlanNotice] = useState('')
  const [drift, setDrift] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const runRef = useRef<Promise<void> | null>(null)
  const planRef = useRef<MatchPlan | null>(stored?.plan ?? null)
  const jobIdRef = useRef(stored?.jobId ?? '')
  const applyRef = useRef<ApplyPlanResult | null>(null)
  const versionRef = useRef(0)
  const forcedRef = useRef(false)
  const startedAtRef = useRef(0)
  const settingsRef = useRef<ExportSettings>(DEFAULT_SETTINGS)
  const projectRef = useRef<ProjectDetail | null>(project)
  const storedRef = useRef(stored)
  projectRef.current = project

  const fail = (exc: unknown) => {
    setError(describeError(exc))
    setExpired(exc instanceof ApiError && exc.status === 409)
    setStage('failed')
  }

  /** 服务端最近一份方案快照：分析跑不了（没 key/没缓存）时的兜底，比本地方案新。 */
  const loadDiskPlan = async (): Promise<LoadedPlan | null> => {
    try {
      const body = await getProjectPlan(projectId)
      savePlan(projectId, { jobId: body.job_id, plan: body.plan })
      return { plan: body.plan, jobId: body.job_id, source: 'disk' }
    } catch {
      return null
    }
  }

  const prepareLatest = async (): Promise<LoadedPlan> => {
    setStage('analyzing')
    try {
      const job = await submitMatch(projectId)
      const done = await pollJob(job.job_id, {
        onUpdate: (next: JobState) => {
          setMatchProgress(next.progress)
          setMatchMessage(next.message)
        },
      })
      if (done.status !== 'done' || !done.result) {
        throw new Error(done.error || '分析没有跑成功，请重新分析')
      }
      savePlan(projectId, { jobId: job.job_id, plan: done.result })
      return { plan: done.result, jobId: job.job_id, source: 'latest' }
    } catch (exc) {
      const disk = await loadDiskPlan()
      if (disk) return disk
      const local = storedRef.current
      if (local?.plan) return { plan: local.plan, jobId: local.jobId, source: 'local' }
      throw exc
    }
  }

  const applyAndRender = async (): Promise<void> => {
    if (!planRef.current) return
    setError('')
    setExpired(false)
    setDrift(false)
    setReused(false)
    setRender(null)
    const settings = settingsRef.current
    setStage('applying')
    setStageMessage('准备写入方案…')
    try {
      const submitted = await startExportJob(projectId, {
        version: versionRef.current || projectRef.current?.version || 1,
        job_id: jobIdRef.current,
        filename: '',
        folder: '',
        logo: settings.logo,
        logo_key: settings.logo_key || 'logo',
        warning: settings.warning,
      })
      const done = await pollJob(submitted.job_id, {
        onUpdate: (job: JobState) => {
          setStage(job.progress >= RENDER_STAGE_PROGRESS ? 'rendering' : 'applying')
          setStageMessage(job.message || '')
        },
      })
      if (done.status !== 'done' || !done.result) {
        throw new Error(done.error || '出片没有跑成功')
      }
      const result = done.result as unknown as ExportJobResult
      applyRef.current = result.apply
      versionRef.current = result.apply.version
      setApply(result.apply)
      const warnings = uniqueWarnings([
        result.apply.warnings ?? [],
        result.rebuild?.warnings ?? [],
        result.render.warnings ?? [],
      ])
      setRender({ ...result.render, warnings })
      setElapsedSec((Date.now() - startedAtRef.current) / 1000)
      setStageMessage('')
      setStage('done')
    } catch (exc) {
      fail(exc)
    }
  }

  const run = async (): Promise<void> => {
    setError('')
    setExpired(false)
    setPlanNotice('')
    setDrift(false)
    setReused(false)
    // 本地部署重新打开已经出过片的工程：成片版本和导出设置都对得上就直接复用，
    // 不再先跑一遍分析。只有用户主动点「重新出片」才绕过这里。
    const cached = reusableOutput(projectRef.current, settingsRef.current)
    if (cached && !forcedRef.current) {
      setRender(cached)
      setReused(true)
      setStage('done')
      return
    }
    let loaded: LoadedPlan
    try {
      loaded = await prepareLatest()
    } catch (exc) {
      fail(exc)
      return
    }
    planRef.current = loaded.plan
    jobIdRef.current = loaded.jobId
    setPlan(loaded.plan)
    setPlanSource(loaded.source)
    if (loaded.source === 'local') setPlanNotice(LOCAL_PLAN_NOTICE)
    const current = projectRef.current
    const reusable = reusableOutput(current, settingsRef.current)
    const mismatched = !current || !planMatchesTimeline(loaded.plan, current.timeline)
    if (reusable && !mismatched && !forcedRef.current) {
      setRender(reusable)
      setReused(true)
      setStage('done')
      return
    }
    if (reusable && mismatched && !forcedRef.current) {
      // 有旧成片但方案比时间轴新：不直接播旧片，让用户确认套用。
      setDrift(true)
      setStage('drift')
      return
    }
    forcedRef.current = false
    await applyAndRender()
  }

  useEffect(() => {
    if (!project) return
    if (versionRef.current <= 0) versionRef.current = project.version
    settingsRef.current = savedSettingsOf(project)
    if (runRef.current) return
    startedAtRef.current = Date.now()
    runRef.current = run()
  }, [attempt, project])

  const retry = () => {
    runRef.current = null
    forcedRef.current = true
    if (!applyRef.current) versionRef.current = projectRef.current?.version ?? 0
    if (!planRef.current) {
      jobIdRef.current = ''
      setMatchProgress(0)
      setMatchMessage('')
    }
    setAttempt((count) => count + 1)
  }

  const rerun = () => {
    runRef.current = null
    applyRef.current = null
    forcedRef.current = true
    setApply(null)
    setRender(null)
    setReused(false)
    setError('')
    setExpired(false)
    setStage('analyzing')
    setAttempt((count) => count + 1)
  }

  const applyLatest = () => {
    runRef.current = null
    startedAtRef.current = Date.now()
    runRef.current = applyAndRender()
  }

  return {
    stage,
    plan,
    apply,
    render,
    error,
    expired,
    elapsedSec,
    matchProgress,
    matchMessage,
    stageMessage,
    reused,
    planSource,
    planNotice,
    drift,
    retry,
    rerun,
    applyLatest,
  }
}
