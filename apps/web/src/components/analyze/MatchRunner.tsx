import { useAnalysisJob } from '../../hooks/useAnalysisJob'
import type { ProjectDetail } from '../../api/types'
import { MatchFailed } from './MatchFailed'
import { MatchProgress } from './MatchProgress'

export interface MatchRunnerProps {
  project: ProjectDetail
  /** 重新提交：普通重试 / 换项目重试都走这里 */
  onRestart: (projectOverride: string) => void
}

export function MatchRunner({ project, onRestart }: MatchRunnerProps) {
  const tracked = useAnalysisJob(project.id)

  if (tracked?.status === 'failed') {
    return (
      <MatchFailed
        project={project}
        message={tracked.error}
        onRetry={() => onRestart('')}
        onRetryWithProject={onRestart}
      />
    )
  }

  return (
    <MatchProgress
      project={project}
      jobId={tracked?.jobId ?? ''}
      startedAt={tracked?.startedAt}
      progress={tracked?.progress ?? 0}
      message={tracked?.message || '正在提交分析任务…'}
    />
  )
}
