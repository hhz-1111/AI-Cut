/** 右下角分析进度小窗：用户从分析页返回后，任务还在后台跑，这里用文字报进度。
 *
 * 多个任务同时跑时**每条一个卡片叠起来**（用户 2026-11-19 反馈：同时传两条时小窗一直闪，
 * 只显示一条、轮询一跳就换成另一条）。排序稳定：运行中/排队中在前按开始时间，已完成的
 * 按完成时间；key 用 projectId（一个工程只有一个任务），轮询只更新卡片内容、不重挂。
 *
 * 最多同时显示 5 条（和上传上限一致），再多并成一条「还有 N 条」。
 * 跑完/失败后卡片不自动消失：点一下回编辑页（完成）或回分析页看原因（失败）。
 * 正在跑/排队的时候不给关，免得用户以为任务没了。
 */

import { useEffect, useState } from 'react'
import { useAnalysisJobs } from '../../hooks/useAnalysisJob'
import { dismissBubble, type TrackedAnalysis } from '../../lib/analysisTracker'
import { navigate, useRoute, type Route } from '../../router'
import { Icon } from '../ui/Icon'
import '../../styles/analysisBubble.css'

/** 同时最多铺 5 张卡片（和上传上限 5 条一致）；再多合并成一条。 */
const MAX_CARDS = 5
/** 分析完成后气泡停留多久（毫秒），然后渐隐并移除。 */
const DONE_BUBBLE_MS = 15_000
/** 渐隐动画时长；和 analysisBubble.css 的 .anb-leave 保持一致。 */
const FADE_MS = 500

function isActive(job: TrackedAnalysis): boolean {
  return job.status !== 'done' && job.status !== 'failed'
}

/** 排队中的任务 status 仍是 running，靠后端写的 message（“排队中（前面还有 N 条）”）认。 */
function isQueued(job: TrackedAnalysis): boolean {
  return isActive(job) && job.message.includes('排队')
}

interface VisibleJobs {
  jobs: TrackedAnalysis[]
  hidden: number
}

/** 当前正在看的分析页那条不重复显示；其余按“活跃在前、完成在后”稳定排序。 */
function visibleJobs(jobs: TrackedAnalysis[], route: Route): VisibleJobs {
  const others = jobs.filter(
    (job) => !(route.name === 'analyze' && route.projectId === job.projectId),
  )
  const active = others.filter(isActive).sort((left, right) => left.startedAt - right.startedAt)
  const finished = others
    .filter((job) => !isActive(job) && !job.dismissed)
    .sort((left, right) => right.updatedAt - left.updatedAt)
  const ordered = [...active, ...finished]
  if (ordered.length <= MAX_CARDS) return { jobs: ordered, hidden: 0 }
  const shown = ordered.slice(0, MAX_CARDS - 1)
  return { jobs: shown, hidden: ordered.length - shown.length }
}

function openJob(job: TrackedAnalysis): void {
  if (job.status === 'done') {
    dismissBubble(job.projectId)
    navigate(`#/p/${encodeURIComponent(job.projectId)}/edit`)
    return
  }
  navigate(`#/p/${encodeURIComponent(job.projectId)}/analyze`)
}

function iconOf(job: TrackedAnalysis) {
  if (isQueued(job)) return <Icon name="clock" size={15} />
  if (isActive(job)) return <Icon name="loader" size={15} className="icon-loader" />
  if (job.status === 'done') return <Icon name="check" size={15} />
  return <Icon name="warning" size={15} />
}

function titleOf(job: TrackedAnalysis): string {
  if (isQueued(job)) return `${job.title || '视频'} · 排队中`
  if (isActive(job)) return job.title || '正在分析视频'
  if (job.status === 'done') return `${job.title || '视频'} · 分析完成`
  return `${job.title || '视频'} · 分析失败`
}

function textOf(job: TrackedAnalysis): string {
  if (isQueued(job)) return job.message
  if (isActive(job)) {
    const percent = Math.round(job.progress)
    return `${percent}% · ${job.message || '正在准备…'}`
  }
  if (job.status === 'done') return '点这里回编辑页，也可以去分析页挑自动/手动'
  return job.error || '点这里看看失败原因'
}

function statusClassOf(job: TrackedAnalysis): string {
  if (isQueued(job)) return 'anb-queued'
  return isActive(job) ? 'anb-running' : `anb-${job.status}`
}

function JobCard({ job }: { job: TrackedAnalysis }) {
  const active = isActive(job)
  const queued = isQueued(job)
  const [leaving, setLeaving] = useState(false)
  // 分析完成后气泡不常驻：15 秒自动渐隐并移除。失败气泡保留，用户还能看到失败原因。
  // 用户提前点掉/进页面时组件卸载，定时器一起清掉，不会误删后来的任务。
  useEffect(() => {
    if (job.status !== 'done') return
    const fade = window.setTimeout(() => setLeaving(true), DONE_BUBBLE_MS)
    const remove = window.setTimeout(() => dismissBubble(job.projectId),
                                     DONE_BUBBLE_MS + FADE_MS)
    return () => {
      window.clearTimeout(fade)
      window.clearTimeout(remove)
    }
  }, [job.status, job.projectId])
  return (
    <div
      className={`anb ${statusClassOf(job)}${leaving ? ' anb-leave' : ''}`}
      role="status"
      onClick={() => openJob(job)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') openJob(job)
      }}
      tabIndex={0}
    >
      <span className="anb-ico">{iconOf(job)}</span>
      <div className="anb-main">
        <strong>{titleOf(job)}</strong>
        <span className="anb-text">{textOf(job)}</span>
        {active && !queued && (
          <span className="anb-bar">
            <i style={{ width: `${Math.max(0, Math.min(100, job.progress))}%` }} />
          </span>
        )}
      </div>
      {!active && (
        <button
          type="button"
          className="anb-x"
          aria-label="关掉提示"
          onClick={(event) => {
            event.stopPropagation()
            dismissBubble(job.projectId)
          }}
        >
          <Icon name="x" size={12} />
        </button>
      )}
    </div>
  )
}

export function AnalysisBubble() {
  const jobs = useAnalysisJobs()
  const route = useRoute()
  const { jobs: visible, hidden } = visibleJobs(jobs, route)
  if (visible.length === 0 && hidden === 0) return null

  return (
    <div className="anb-stack">
      {visible.map((job) => <JobCard key={job.projectId} job={job} />)}
      {hidden > 0 && (
        <div className="anb anb-more" role="status">
          <span className="anb-ico"><Icon name="list" size={15} /></span>
          <div className="anb-main">
            <strong>还有 {hidden} 条分析任务</strong>
          </div>
        </div>
      )}
    </div>
  )
}
