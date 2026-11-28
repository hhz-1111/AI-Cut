import { useEffect, useRef, useState } from 'react'
import type { ProjectDetail } from '../../api/types'
import { clamp, formatDuration } from '../../lib/format'
import { ANALYZE_STEPS, stepIndexOfMessage } from '../../lib/job'
import { Icon } from '../ui/Icon'
import { AnalyzeTopBar } from './AnalyzeTopBar'
import { MatchSkeleton } from './MatchSkeleton'
import { MatchSteps } from './MatchSteps'
import { projectChips, sourceFilename } from './facts'

function useElapsed(jobId: string, startedAt?: number): number {
  const [elapsed, setElapsed] = useState(() => (
    startedAt && Number.isFinite(startedAt)
      ? Math.max(0, (Date.now() - startedAt) / 1000)
      : 0
  ))
  useEffect(() => {
    // 用任务自己的开始时间：从首页气泡切回来不能重新从 0 算。
    const begin = startedAt && Number.isFinite(startedAt) ? startedAt : Date.now()
    const tick = () => setElapsed(Math.max(0, (Date.now() - begin) / 1000))
    tick()
    const timer = window.setInterval(tick, 1000)
    return () => window.clearInterval(timer)
  }, [jobId, startedAt])
  return elapsed
}

interface ShownProgress {
  step: number
  progress: number
}

/** 步骤和进度只许往前走：判镜头和读原片文字是并行报进度的，晚到的小值不能让界面倒退。 */
function useMonotonicProgress(jobId: string, rawStep: number, rawProgress: number): ShownProgress {
  const stateRef = useRef<ShownProgress & { jobId: string }>({
    jobId: '\u0000', step: -1, progress: 0,
  })
  if (stateRef.current.jobId !== jobId) {
    stateRef.current = { jobId, step: -1, progress: 0 }
  }
  const shown = stateRef.current
  if (rawStep > shown.step) shown.step = rawStep
  if (rawProgress > shown.progress) shown.progress = rawProgress
  return { step: shown.step, progress: shown.progress }
}

export interface MatchProgressProps {
  project: ProjectDetail
  jobId: string
  /** 任务开始时间戳（毫秒），从分析追踪记录里带过来。 */
  startedAt?: number
  progress: number
  message: string
}

export function MatchProgress({ project, jobId, startedAt, progress, message }: MatchProgressProps) {
  const elapsed = useElapsed(jobId, startedAt)
  const rawStep = message ? stepIndexOfMessage(message) : -1
  const current = useMonotonicProgress(jobId, rawStep, clamp(progress, 0, 100))
  const shown = current.progress
  const chips = projectChips(project.timeline)
  const nowText = message || '正在提交分析任务…'
  const ringStyle = {
    background: `conic-gradient(var(--brand) 0 ${shown}%, #eef0f4 ${shown}% 100%)`,
  }

  return (
    <div className="app">
      <AnalyzeTopBar
        title={project.title}
        subtitle={sourceFilename(project.timeline) || '正在分析'}
        right={
          <span className="chip chip-live">
            <span className="dot-live" />
            正在分析
          </span>
        }
      />
      <div className="wrap an-analyze-wrap">
        <section className="card an-analyze-card">
          <div className="an-ring" style={ringStyle}>
            <div className="an-ring-inner">
              <strong>
                {Math.round(shown)}
                <span>%</span>
              </strong>
              <span>已用 {formatDuration(elapsed)}</span>
            </div>
          </div>
          <div className="an-copy">
            <h2>正在理解这条片子</h2>
            <div className="an-now">
              <span className="dot-live" />
              <span>{current.step >= 0 ? ANALYZE_STEPS[current.step] : '准备中'}</span>
              <b>{nowText}</b>
            </div>
            <div className="progress-track an-progress">
              <div className="progress-fill" style={{ width: `${shown}%` }} />
            </div>
            <MatchSteps current={current.step} />
          </div>
        </section>

        <div className="info-strip" style={{ marginTop: 18 }}>
          <span className="info-pill">
            <Icon name="film" size={14} />
            {chips.size}
          </span>
          <span className="info-pill">
            <b>{chips.fps}</b> fps
          </span>
          <span className="info-pill">
            <Icon name="clock" size={14} />
            {chips.duration}
          </span>
          <span className="info-pill">{chips.frames}</span>
          <span className="info-pill an-auto-pill">分析结果会自动保存，关掉页面再打开也能接上</span>
        </div>

        <div className="tip" style={{ marginTop: 18 }}>
          <Icon name="info" />
          <span>
            第一次分析一条新片子要调多模态模型，大约 3–7 分钟。你可以先返回去干别的：
            分析会在后台继续跑，右下角小窗能看到进度，回来这个页面也能接着看；同一个文件再分析会直接命中缓存。
          </span>
        </div>

        <MatchSkeleton />
      </div>
    </div>
  )
}
