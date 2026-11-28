import { useEffect, useRef, useState } from 'react'
import type { MatchPlan, ProjectDetail } from '../api/types'
import { getProjectPlan } from '../api/client'
import { useAnalysisJob } from '../hooks/useAnalysisJob'
import { useProject } from '../hooks/useProject'
import { ensureAnalysis, forgetAnalysis, restartAnalysis } from '../lib/analysisTracker'
import { isDigitalHumanTimeline } from '../lib/digitalTimeline'
import { clearPlan, savePlan } from '../lib/storage'
import { AnalyzeTopBar } from '../components/analyze/AnalyzeTopBar'
import { loadFreshPlan, emptyPlanOf, isNoScriptError } from '../components/analyze/facts'
import { MatchRunner } from '../components/analyze/MatchRunner'
import { ReadyView } from '../components/analyze/ReadyView'
import { ReanalyzeModal } from '../components/analyze/ReanalyzeModal'
import { EmptyState } from '../components/ui/EmptyState'
import { Icon } from '../components/ui/Icon'
import { Spinner } from '../components/ui/Spinner'
import '../styles/analyze.css'

export interface AnalyzePageProps {
  projectId: string
}

function hasSource(project: ProjectDetail): boolean {
  return String(project.timeline.base?.asset_id ?? '') !== ''
}

function LoadingView() {
  return (
    <div className="app">
      <AnalyzeTopBar title="正在打开工程" right={<Spinner />} />
      <div className="wrap an-analyze-wrap">
        <div className="an-loading">
          <Spinner label="正在打开工程…" />
        </div>
      </div>
    </div>
  )
}

function ErrorView({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="app">
      <AnalyzeTopBar
        title="工程"
        subtitle="打开失败"
        right={<span className="chip chip-c5">读不到工程</span>}
      />
      <div className="wrap an-analyze-wrap">
        <div className="an-banner">
          <strong>打不开这个工程</strong>
          <span>{message}</span>
          <div className="an-banner-actions">
            <button type="button" className="btn btn-sm" onClick={onRetry}>
              <Icon name="refresh" />
              重试
            </button>
            <a className="btn btn-sm btn-ghost" href="#/">
              回首页
            </a>
          </div>
        </div>
      </div>
    </div>
  )
}

function NoSourceView({ project }: { project: ProjectDetail }) {
  return (
    <div className="app">
      <AnalyzeTopBar
        title={project.title}
        subtitle="还没指定源片"
        right={<span className="chip">缺少源片</span>}
      />
      <div className="wrap an-analyze-wrap">
        <EmptyState
          icon="upload"
          title="这条片子还没上传/指定源片"
          hint="回首页上传一条不带前贴的后贴口播视频，上传完会自动建工程，再回到这里分析。"
        >
          <a className="btn btn-primary btn-sm" href="#/">
            回首页上传
          </a>
        </EmptyState>
      </div>
    </div>
  )
}

function DigitalProjectView({ project }: { project: ProjectDetail }) {
  return (
    <div className="app">
      <AnalyzeTopBar
        title={project.title}
        subtitle="数字人成片工程"
        right={<span className="chip chip-c3">不需要智能换空镜</span>}
      />
      <div className="wrap an-analyze-wrap">
        <EmptyState
          icon="film"
          title="这是数字人成片的工程"
          hint="它的空镜和整轨字幕是「应用到工程」时生成的，不走智能换空镜分析。回成片工程打开编辑器就能改。"
        >
          <a className="btn btn-primary btn-sm" href="#/digital-human">回成片工程</a>
          <a className="btn btn-sm" href={`#/p/${encodeURIComponent(project.id)}/edit`}>
            去编辑器
          </a>
        </EmptyState>
      </div>
    </div>
  )
}

export function AnalyzePage({ projectId }: AnalyzePageProps) {
  return <AnalyzePageBody key={projectId} projectId={projectId} />
}

function AnalyzePageBody({ projectId }: AnalyzePageProps) {
  const { project, loading, error, reload } = useProject(projectId)
  const tracked = useAnalysisJob(projectId)
  const [plan, setPlan] = useState<MatchPlan | null>(
    () => loadFreshPlan(projectId)?.plan ?? null,
  )
  const [confirming, setConfirming] = useState(false)
  /** 进页面先问后端要「最近一次方案」：本地方案按浏览器/端口存，换窗口或端口就丢了，
   *  直接自动重投会让用户莫名其妙重跑一遍分析。 */
  const [probingPlan, setProbingPlan] = useState(false)
  const probedRef = useRef('')
  const sourceReady = project ? hasSource(project) : false
  const digital = project ? isDigitalHumanTimeline(project.timeline) : false

  // 数字人工程不归智能换空镜管：清掉它残留的分析气泡/缓存，绝不提交分析。
  useEffect(() => {
    if (digital) forgetAnalysis(projectId)
  }, [digital, projectId])

  // 后台任务跑完了：方案已经由 tracker 落盘，这里直接切到完成页
  useEffect(() => {
    if (tracked?.status === 'done' && tracked.result) setPlan(tracked.result)
  }, [tracked?.status, tracked?.result])

  // 进页面把没跑完的任务接回来。tracker 里已经有记录（跑/完成/失败）就交给它，
  // 不能在这里自动重投，否则失败一次就会无限循环提交、反复花钱。
  // 本地没有方案时先去后端找「最近一次方案」，找到了就按完成页展示，避免重新分析；
  // 只有后端也没有（404）才提交新分析。
  useEffect(() => {
    if (!project || !sourceReady || plan || digital) return
    if (tracked) return
    if (probedRef.current === projectId) return
    probedRef.current = projectId
    let alive = true
    setProbingPlan(true)
    void getProjectPlan(projectId).then((found) => {
      if (!alive) return
      savePlan(projectId, { jobId: found.job_id, plan: found.plan })
      setPlan(found.plan)
    }).catch(() => {
      if (!alive) return
      ensureAnalysis(projectId, { title: project.title })
    }).finally(() => {
      if (alive) setProbingPlan(false)
    })
    return () => { alive = false }
  }, [project, sourceReady, plan, tracked, projectId, digital])

  const restart = (projectOverride = '') => {
    clearPlan(projectId)
    setPlan(null)
    setConfirming(false)
    restartAnalysis(projectId, { title: project?.title ?? '', forcedProject: projectOverride })
  }

  if (!project) {
    if (loading) return <LoadingView />
    return <ErrorView message={error || '打不开这个工程'} onRetry={reload} />
  }
  if (digital) return <DigitalProjectView project={project} />
  if (!sourceReady) return <NoSourceView project={project} />
  if (probingPlan && !plan && !tracked) return <LoadingView />
  if (plan) {
    return (
      <>
        <ReadyView
          project={project}
          plan={plan}
          onReanalyze={() => setConfirming(true)}
          onSwitchProject={(nextProject) => restart(nextProject)}
        />
        <ReanalyzeModal
          open={confirming}
          onClose={() => setConfirming(false)}
          onConfirm={() => restart()}
        />
      </>
    )
  }
  // 没读到画面字幕不是死路：按「0 段空镜」的完成页展示，让用户自己手动加空镜。
  if (tracked?.status === 'failed' && isNoScriptError(tracked.error)) {
    return (
      <>
        <ReadyView
          project={project}
          plan={emptyPlanOf(project.timeline)}
          noScript
          onReanalyze={() => setConfirming(true)}
          onSwitchProject={(nextProject) => restart(nextProject)}
        />
        <ReanalyzeModal
          open={confirming}
          onClose={() => setConfirming(false)}
          onConfirm={() => restart()}
        />
      </>
    )
  }
  return <MatchRunner project={project} onRestart={restart} />
}
