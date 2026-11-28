/**
 * 导出弹窗的"跑腿"：拉默认值 → 预检（字幕会不会压住警示语）→ 提交渲染。
 * UI 状态都收在这里，组件只负责画；纯逻辑在 exportModel.ts。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { checkExport, getExportOptions } from '../../api/client'
import { startExportJob, type ExportJobResult } from '../../api/clientExport'
import type { ExportOptions, ExportOverlayMeta, ProjectDetail, RenderResult } from '../../api/types'
import { describeError } from '../../lib/errors'
import { pollJob } from '../../lib/job'
import { toast } from '../../lib/toast'
import {
  buildCheckBody,
  buildPreviewBody,
  buildRenderBody,
  draftForPreview,
  draftFromOptions,
  isWarning,
  rememberFolder,
  type ExportDraft,
} from './exportModel'

export type ExportPhase = 'form' | 'rendering' | 'result'

export interface ExportRunnerArgs {
  projectId: string
  open: boolean
  mode: 'export' | 'preview'
  project: ProjectDetail | null
  /** 打开时就有可复用的成片（预览按钮命中缓存），直接显示结果。 */
  seedResult?: RenderResult | null
  onApplied?: (result: RenderResult) => void
  onBusyChange?: (busy: boolean) => void
}

export interface ExportRunner {
  phase: ExportPhase
  options: ExportOptions | null
  optionsError: string
  draft: ExportDraft
  /** 阻断导出的问题（预检给的，已是人话）。 */
  problems: string[]
  /** 不挡导出、但该让用户知道的事。 */
  notes: string[]
  checking: boolean
  /** 当前开关组合已经检查过一次（用来显示"字幕和角标不冲突"）。 */
  checked: boolean
  result: RenderResult | null
  error: string
  /** 后台出片任务的当前进度文案（渲染 x/y 帧…） */
  progressText: string
  updateDraft: (patch: Partial<ExportDraft>) => void
  submit: () => void
  again: () => void
  retry: () => void
  reloadOptions: () => void
}

const EMPTY_DRAFT: ExportDraft = {
  filename: '', folder: '', logo: true, logo_key: 'logo', warning: '',
  canvas: null, fps: '',
}
const CHECK_DELAY_MS = 250

/** 角标图打开时先预加载一遍：第一次切换时不会再"闪"一下才画出缩略图。 */
const prefetched = new Set<string>()
function prefetchOverlayImages(metas: Array<ExportOverlayMeta | null | undefined>): void {
  for (const meta of metas) {
    const url = meta?.preview_url
    if (!url || prefetched.has(url)) continue
    prefetched.add(url)
    const image = new Image()
    image.src = url
  }
}

export function useExportRunner(args: ExportRunnerArgs): ExportRunner {
  const { projectId, open, mode, project, seedResult } = args
  const [phase, setPhase] = useState<ExportPhase>(seedResult ? 'result' : 'form')
  const [options, setOptions] = useState<ExportOptions | null>(null)
  const [optionsError, setOptionsError] = useState('')
  const [draft, setDraft] = useState<ExportDraft>(EMPTY_DRAFT)
  const [problems, setProblems] = useState<string[]>([])
  const [notes, setNotes] = useState<string[]>([])
  const [checking, setChecking] = useState(false)
  const [checked, setChecked] = useState(false)
  const [result, setResult] = useState<RenderResult | null>(seedResult ?? null)
  const [error, setError] = useState('')
  const [progressText, setProgressText] = useState('')
  const [optionsAttempt, setOptionsAttempt] = useState(0)

  // 回调/工程会被父组件每次渲染换新引用，用 ref 拿最新值，避免 effect 重跑把弹窗状态冲掉
  const projectRef = useRef<ProjectDetail | null>(project)
  projectRef.current = project
  const seedRef = useRef<RenderResult | null | undefined>(seedResult)
  seedRef.current = seedResult
  const appliedRef = useRef(args.onApplied)
  appliedRef.current = args.onApplied
  const busyCbRef = useRef(args.onBusyChange)
  busyCbRef.current = args.onBusyChange

  const draftRef = useRef(draft)
  draftRef.current = draft
  const problemsRef = useRef(problems)
  problemsRef.current = problems
  const busyRef = useRef(false)

  const runRender = useCallback(async (next: ExportDraft) => {
    if (busyRef.current) return
    const version = projectRef.current?.version
    const body = mode === 'preview'
      ? buildPreviewBody(next, version)
      : buildRenderBody(next, version)
    if (!body) {
      setError(mode === 'preview' ? '预览设置不完整' : '导出设置不完整：先检查文件名和保存文件夹')
      setPhase('form')
      return
    }
    busyRef.current = true
    setError('')
    setChecking(false)
    setProgressText('')
    setPhase('rendering')
    busyCbRef.current?.(true)
    try {
      // 手动导出只渲染：时间轴和字幕已经编辑好了，不重写方案、不重建字幕。
      // 走后台 job 为了统一：能看到"渲染中 x/y 帧"，也不会卡住同步请求。
      const submitted = await startExportJob(projectId, {
        ...body,
        apply_plan: false,
        rebuild_subtitles: false,
      })
      const done = await pollJob(submitted.job_id, {
        onUpdate: (job) => setProgressText(job.message || ''),
      })
      if (done.status !== 'done' || !done.result) {
        throw new Error(done.error || '出片没有跑成功')
      }
      const rendered = (done.result as unknown as ExportJobResult).render
      setResult(rendered)
      setPhase('result')
      if (body.folder) rememberFolder(body.folder)
      toast('ok', mode === 'preview' ? '预览成片已经生成' : '成片已经导出，可以下载了')
      appliedRef.current?.(rendered)
    } catch (exc) {
      setError(describeError(exc))
      setPhase('form')
    } finally {
      busyRef.current = false
      setProgressText('')
      busyCbRef.current?.(false)
    }
  }, [projectId, mode])

  useEffect(() => {
    if (!open) return
    let alive = true
    setError('')
    setProblems([])
    setNotes([])
    setChecking(false)
    setChecked(false)
    if (seedRef.current) {
      setResult(seedRef.current)
      setPhase('result')
      return
    }
    setOptionsError('')
    setPhase('form')
    setResult(null)
    const title = projectRef.current?.title ?? ''
    getExportOptions(projectId)
      .then((next) => {
        if (!alive) return
        setOptions(next)
        prefetchOverlayImages([next.logo, ...(next.logo_options ?? []), ...next.warnings])
        const baseDraft = mode === 'preview'
          ? draftForPreview(next, projectRef.current, title)
          : draftFromOptions(next, projectRef.current, title)
        // 默认文件夹只在 draftFromOptions 里决定：本工程上次导出的目录 > 工程默认目录。
        // 不再用浏览器 localStorage 的“最近目录”覆盖它，避免串到别的工程。
        setDraft(baseDraft)
        if (mode === 'preview') void runRender(baseDraft)
      })
      .catch((exc) => {
        if (alive) setOptionsError(describeError(exc))
      })
    return () => {
      alive = false
    }
  }, [open, projectId, mode, optionsAttempt, runRender])

  // 预检：开关一变就重新算。**检查中保留上一次结果、状态行高度固定** ——
  // 之前是"正在检查…"行换掉整块结果，每切一次弹窗就长高 36px/缩回，看起来就是一闪一闪。
  useEffect(() => {
    if (!open || mode !== 'export' || phase !== 'form' || !options || !isWarning(draft.warning)) {
      setChecking(false)
      setProblems([])
      setNotes([])
      setChecked(false)
      return
    }
    const checkBody = buildCheckBody(draft)
    if (!checkBody) {
      setChecking(false)
      return
    }
    const state = { alive: true }
    setChecking(true)
    const timer = window.setTimeout(() => {
      checkExport(projectId, checkBody)
        .then((result) => {
          if (!state.alive) return
          setProblems(result.problems ?? [])
          setNotes(result.warnings ?? [])
          setChecked(true)
        })
        .catch(() => {
          // 预检接口挂了不挡导出：后端渲染时还会再校验，最多多等一次报错
          if (state.alive) setChecked(true)
        })
        .finally(() => {
          if (state.alive) setChecking(false)
        })
    }, CHECK_DELAY_MS)
    return () => {
      state.alive = false
      window.clearTimeout(timer)
    }
  }, [open, mode, phase, options, projectId, draft.logo, draft.warning,
      draft.canvas?.w, draft.canvas?.h])

  const updateDraft = useCallback((patch: Partial<ExportDraft>) => {
    setError('')
    setDraft((prev) => ({ ...prev, ...patch }))
  }, [])

  const submit = useCallback(() => {
    if (busyRef.current || problemsRef.current.length > 0) return
    void runRender(draftRef.current)
  }, [runRender])

  const again = useCallback(() => {
    setPhase('form')
    setResult(null)
    setError('')
  }, [])

  const retry = useCallback(() => {
    void runRender(draftRef.current)
  }, [runRender])

  const reloadOptions = useCallback(() => setOptionsAttempt((count) => count + 1), [])

  return {
    phase,
    options,
    optionsError,
    draft,
    problems,
    notes,
    checking,
    checked,
    result,
    error,
    progressText,
    updateDraft,
    submit,
    again,
    retry,
    reloadOptions,
  }
}
