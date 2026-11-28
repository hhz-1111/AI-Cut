import { mediaThumbUrl, outputUrl } from '../../api/client'
import type { ApplyPlanResult, MatchPlan, RenderExportInfo, RenderResult } from '../../api/types'
import { useMediaVersions } from '../../hooks/useMediaVersions'
import { formatBytes } from '../../lib/format'
import { navigate } from '../../router'
import { Icon } from '../ui/Icon'
import { ResultFileCard } from './ResultFileCard'

export interface ResultViewProps {
  projectId: string
  plan: MatchPlan | null
  apply: ApplyPlanResult | null
  render: RenderResult
  /** 成片是之前出好的，没有重新生成。 */
  reused?: boolean
  onRerun: () => void
  /** 打开共用的导出设置弹窗。 */
  onOpenExport?: () => void
  /** 工程记录里上次导出的位置（刷新工程后 render 里就没有了）。 */
  exportInfo?: RenderExportInfo | null
}

function planAssetIds(plan: MatchPlan | null): string[] {
  const ids: string[] = []
  for (const segment of plan?.segments ?? []) {
    for (const piece of segment.pieces ?? []) {
      if (piece.asset_id && !ids.includes(piece.asset_id)) ids.push(piece.asset_id)
    }
  }
  return ids
}

function posterOf(plan: MatchPlan | null, mediaVersions: Record<string, string>): string | undefined {
  const assetId = plan?.segments[0]?.pieces[0]?.asset_id
  return assetId ? mediaThumbUrl(assetId, 1, 640, mediaVersions[assetId]) : undefined
}

function SuccessCard(props: { plan: MatchPlan | null; apply: ApplyPlanResult | null; reused: boolean }) {
  const { plan, apply, reused } = props
  const replaced = apply?.brolls ?? plan?.segments.length
  return (
    <section className="au-success">
      <div className="au-ok">
        <Icon name="check" size={22} />
      </div>
      <div>
        <h2>{reused ? '这条片子已经出过' : '出片完成'}</h2>
        <p>
          {replaced ? `${replaced} 段空镜已替换 · ` : ''}
          总时长和原片一致 · 音量没有重算
        </p>
      </div>
    </section>
  )
}

function ResultStats({ render }: { render: RenderResult }) {
  return (
    <dl className="au-mini">
      <div>
        <dt>渲染耗时</dt>
        <dd>{render.elapsed_sec > 0 ? `${render.elapsed_sec.toFixed(1)}s` : '沿用上次'}</dd>
      </div>
      <div>
        <dt>画布</dt>
        <dd>
          {render.canvas.w}×{render.canvas.h}
        </dd>
      </div>
      <div>
        <dt>文件大小</dt>
        <dd>{formatBytes(render.size_bytes)}</dd>
      </div>
      <div>
        <dt>帧数</dt>
        <dd>{render.frames}</dd>
      </div>
    </dl>
  )
}

interface ResultActionsProps {
  projectId: string
  filename: string
  onRerun: () => void
  onOpenExport?: () => void
}

function ResultActions({ projectId, filename, onRerun, onOpenExport }: ResultActionsProps) {
  return (
    <div className="au-actions">
      <a className="btn btn-primary" href={outputUrl(projectId)} download={filename}>
        <Icon name="download" />
        下载视频
      </a>
      {onOpenExport && (
        <button type="button" className="btn" onClick={onOpenExport}>
          <Icon name="folder" />
          导出设置
        </button>
      )}
      <button
        type="button"
        className="btn"
        onClick={() => navigate(`#/p/${encodeURIComponent(projectId)}/edit`)}
      >
        <Icon name="grid" />
        逐段看
      </button>
      <button type="button" className="btn btn-ghost" onClick={onRerun}>
        <Icon name="refresh" />
        重新出片
      </button>
    </div>
  )
}

/** 成片导出到用户文件夹后，把完整路径显示出来（没导出过就不显示）。 */
function ExportLocation({ info }: { info: RenderExportInfo | null | undefined }) {
  if (!info) return null
  return (
    <div className="exp-location">
      <span className="exp-loc-ico">
        <Icon name="folder" size={16} />
      </span>
      <span className="exp-loc-text">
        <small>已导出到</small>
        <strong title={info.path}>{info.path}</strong>
        {info.renamed && <em>目标文件夹已有同名文件，已自动改名</em>}
      </span>
    </div>
  )
}

export function ResultView(props: ResultViewProps) {
  const {
    projectId, plan, apply, render, reused = false, onRerun, onOpenExport, exportInfo,
  } = props
  const filename = render.filename || '成片.mp4'
  const warnings = [...new Set([...(apply?.warnings ?? []), ...(render.warnings ?? [])])]
  const mediaVersions = useMediaVersions(planAssetIds(plan))

  return (
    <div className="au-grid">
      <div className="au-stage">
        <video className="au-video" controls src={outputUrl(projectId)} poster={posterOf(plan, mediaVersions)} />
      </div>
      <div className="au-side">
        <SuccessCard plan={plan} apply={apply} reused={reused} />
        {reused && (
          <div className="au-reuse-tip">
            <Icon name="info" size={15} />
            <span>这次没有重新渲染：时间轴内容没变，直接打开上次的成片。想重做点「重新出片」。</span>
          </div>
        )}
        {warnings.length > 0 && (
          <div className="au-warns">
            {warnings.map((warning) => (
              <div className="au-warn" key={warning}>
                <Icon name="warning" size={15} />
                <span>{warning}</span>
              </div>
            ))}
          </div>
        )}
        <ResultStats render={render} />
        <ResultFileCard plan={plan} apply={apply} render={render} />
        <ExportLocation info={render.export ?? exportInfo} />
        <ResultActions
          projectId={projectId}
          filename={filename}
          onRerun={onRerun}
          onOpenExport={onOpenExport}
        />
        <div className="tip">
          <Icon name="info" />
          <span>如果某一两段想换一下，点「逐段看」进入手动编辑；已经出好的片子不会丢。</span>
        </div>
      </div>
    </div>
  )
}
