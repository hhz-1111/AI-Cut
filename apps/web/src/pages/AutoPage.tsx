import { useEffect, useState } from 'react'
import { loadPlan } from '../lib/storage'
import { useProject } from '../hooks/useProject'
import { AutoRunView } from '../components/auto/AutoRunView'
import { AutoTopBar } from '../components/auto/AutoTopBar'
import { useAutoRun } from '../components/auto/useAutoRun'
import { ExportDialog } from '../components/editor/ExportDialog'
import { Icon } from '../components/ui/Icon'
import { Spinner } from '../components/ui/Spinner'
import '../styles/auto.css'

export interface AutoPageProps {
  projectId: string
}

function LoadingView({ projectId }: { projectId: string }) {
  return (
    <div className="app">
      <AutoTopBar projectId={projectId} title="正在打开工程" right={<Spinner />} />
      <div className="wrap">
        <div className="au-loading">
          <Spinner label="正在打开工程…" />
        </div>
      </div>
    </div>
  )
}

interface ProjectErrorViewProps {
  projectId: string
  message: string
  onRetry: () => void
}

function ProjectErrorView({ projectId, message, onRetry }: ProjectErrorViewProps) {
  return (
    <div className="app">
      <AutoTopBar
        projectId={projectId}
        title="自动出片"
        subtitle="打开失败"
        right={<span className="chip chip-c5">读不到工程</span>}
      />
      <div className="wrap">
        <div className="au-banner">
          <strong>打不开这个工程</strong>
          <span>{message}</span>
          <div className="au-actions">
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

export function AutoPage({ projectId }: AutoPageProps) {
  return <AutoPageBody key={projectId} projectId={projectId} />
}

function AutoPageBody({ projectId }: AutoPageProps) {
  const [stored] = useState(() => loadPlan(projectId))
  const { project, loading, error, reload } = useProject(projectId)
  const run = useAutoRun(projectId, stored, project)
  const [exportOpen, setExportOpen] = useState(false)
  // 出片后工程版本/成片记录都变了：刷新一次，重新出片/复用判断才不会被旧快照带偏。
  useEffect(() => {
    if (run.stage === 'done' && !run.reused) reload()
  }, [run.stage, run.reused, reload])

  if (!project) {
    if (loading) return <LoadingView projectId={projectId} />
    return (
      <ProjectErrorView
        projectId={projectId}
        message={error || '打不开这个工程'}
        onRetry={reload}
      />
    )
  }

  const title = project.title || stored?.plan.project || run.plan?.project || '自动出片'
  return (
    <>
      <AutoRunView
        projectId={projectId}
        title={title}
        run={run}
        onOpenExport={() => setExportOpen(true)}
        exportInfo={project.output?.export ?? null}
      />
      {exportOpen && (
        <ExportDialog
          open
          mode="export"
          projectId={projectId}
          project={project}
          onClose={() => setExportOpen(false)}
          onApplied={() => reload()}
        />
      )}
    </>
  )
}
