import { clearPlan } from '../../lib/storage'
import { navigate } from '../../router'
import type { RenderExportInfo } from '../../api/types'
import { Icon } from '../ui/Icon'
import { AutoPreparing } from './AutoPreparing'
import { AutoProgress } from './AutoProgress'
import { AutoRunning } from './AutoRunning'
import { AutoTopBar } from './AutoTopBar'
import { ResultView } from './ResultView'
import type { AutoRun, AutoStage } from './useAutoRun'

export interface AutoRunViewProps {
  projectId: string
  title: string
  run: AutoRun
  /** 打开共用的导出设置弹窗（自动出片结果页的「导出设置」按钮）。 */
  onOpenExport?: () => void
  /** 工程记录里上次导出的位置。 */
  exportInfo?: RenderExportInfo | null
}

function statusChip(stage: AutoStage) {
  if (stage === 'done') {
    return (
      <span className="chip chip-c3">
        <Icon name="check" size={12} />
        已出片
      </span>
    )
  }
  if (stage === 'failed') return <span className="chip chip-c5">出片失败</span>
  if (stage === 'drift') return <span className="chip chip-c5">方案比时间轴新</span>
  if (stage === 'analyzing') {
    return (
      <span className="chip chip-live">
        <span className="dot-live" />
        正在准备分析结果
      </span>
    )
  }
  return (
    <span className="chip chip-live">
      <span className="dot-live" />
      {stage === 'applying' ? '正在写入方案' : '正在渲染'}
    </span>
  )
}

function FailedView({ projectId, title, run }: AutoRunViewProps) {
  const analyzePath = `#/p/${encodeURIComponent(projectId)}/analyze`
  const rerun = () => {
    clearPlan(projectId)
    navigate(analyzePath)
  }

  return (
    <div className="app">
      <AutoTopBar projectId={projectId} title={title} subtitle="自动出片" right={statusChip(run.stage)} />
      <div className="wrap">
        {run.plan && (
          <AutoProgress stage={run.stage} apply={run.apply} render={run.render} elapsedSec={run.elapsedSec} message={run.stageMessage} />
        )}
        <section className="card au-error-card">
          <div className="au-error-head">
            <span className="au-error-icon">
              <Icon name="warning" size={22} />
            </span>
            <div>
              <h2>{run.expired ? '分析结果过期' : '出片没成功'}</h2>
              <p>{run.error}</p>
            </div>
          </div>
          <div className="au-actions">
            {run.expired || !run.plan ? (
              <button type="button" className="btn btn-primary" onClick={rerun}>
                <Icon name="refresh" />
                重新分析
              </button>
            ) : (
              <button type="button" className="btn btn-primary" onClick={run.retry}>
                <Icon name="refresh" />
                重试
              </button>
            )}
            <a className="btn btn-ghost" href="#/">
              回首页
            </a>
          </div>
          {run.planNotice && (
            <div className="tip">
              <Icon name="info" />
              <span>{run.planNotice}</span>
            </div>
          )}
          {run.expired && (
            <div className="tip">
              <Icon name="info" />
              <span>后端重启过，内存里的分析任务没了。重新分析一下，同一个文件会命中缓存，很快。</span>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}

/** 有旧成片、但最新方案和时间轴对不上：别直接播旧片，先让用户确认套用最新方案。 */
function DriftView({ projectId, title, run }: AutoRunViewProps) {
  return (
    <div className="app">
      <AutoTopBar projectId={projectId} title={title} subtitle="自动出片" right={statusChip(run.stage)} />
      <div className="wrap">
        <section className="card au-error-card">
          <div className="au-error-head">
            <span className="au-error-icon">
              <Icon name="warning" size={22} />
            </span>
            <div>
              <h2>配镜方案比时间轴新</h2>
              <p>
                最新配镜方案里的素材比工程时间轴更合适（比如「体态更加挺拔」这一段已经换成对镜展示身材），
                但工程里的空镜还是旧的。直接播旧成片会继续用错素材。
              </p>
            </div>
          </div>
          <div className="au-actions">
            <button type="button" className="btn btn-primary" onClick={run.applyLatest}>
              <Icon name="refresh" />
              套用最新方案并出片
            </button>
            <a className="btn btn-ghost" href={`#/p/${encodeURIComponent(projectId)}/edit`}>
              先去手动精修看看
            </a>
          </div>
          <div className="tip">
            <Icon name="info" />
            <span>套用会按最新方案重写空镜区间和素材，然后自动重建字幕、重新渲染。手动拖过的区间会被覆盖。</span>
          </div>
        </section>
      </div>
    </div>
  )
}

function DoneView({ projectId, title, run, onOpenExport, exportInfo }: AutoRunViewProps) {
  if (!run.render) return <AutoRunning stage={run.stage} />
  return (
    <div className="app">
      <AutoTopBar projectId={projectId} title={title} subtitle="自动出片" right={statusChip(run.stage)} />
      <div className="wrap">
        {run.planNotice && (
          <div className="au-reuse-tip">
            <Icon name="warning" size={15} />
            <span>{run.planNotice}</span>
          </div>
        )}
        {!run.reused && (
          <AutoProgress stage={run.stage} apply={run.apply} render={run.render} elapsedSec={run.elapsedSec} message={run.stageMessage} />
        )}
        <ResultView
          projectId={projectId}
          plan={run.plan}
          apply={run.apply}
          render={run.render}
          reused={run.reused}
          onRerun={run.rerun}
          onOpenExport={onOpenExport}
          exportInfo={exportInfo}
        />
      </div>
    </div>
  )
}

export function AutoRunView({ projectId, title, run, onOpenExport, exportInfo }: AutoRunViewProps) {
  if (run.stage === 'failed') return <FailedView projectId={projectId} title={title} run={run} />
  if (run.stage === 'drift') return <DriftView projectId={projectId} title={title} run={run} />
  if (run.stage === 'done') {
    return (
      <DoneView
        projectId={projectId}
        title={title}
        run={run}
        onOpenExport={onOpenExport}
        exportInfo={exportInfo}
      />
    )
  }

  return (
    <div className="app">
      <AutoTopBar projectId={projectId} title={title} subtitle="自动出片" right={statusChip(run.stage)} />
      <div className="wrap">
        {run.stage === 'analyzing' ? (
          <AutoPreparing progress={run.matchProgress} message={run.matchMessage} />
        ) : (
          <>
            <AutoProgress stage={run.stage} apply={run.apply} render={run.render} elapsedSec={run.elapsedSec} message={run.stageMessage} />
            <AutoRunning stage={run.stage} />
          </>
        )}
      </div>
    </div>
  )
}
