import type { ApplyPlanResult, MatchPlan, RenderResult } from '../../api/types'
import { formatDuration, parseFps } from '../../lib/format'
import { Icon } from '../ui/Icon'

export interface ResultFileCardProps {
  plan: MatchPlan | null
  apply: ApplyPlanResult | null
  render: RenderResult
}

export function ResultFileCard({ plan, apply, render }: ResultFileCardProps) {
  const output = render.output || 'workspace/output/'
  // 帧数是工程帧数、画面上是成片帧率：时长用成片 fps 除（老的 plan.fps 是源片 fps，
  // 25fps 源 + 30fps 工程会把时长显示大约偏 20%）。
  const fps = render.fps ? parseFps(render.fps) : (plan?.fps || 30)
  const duration = formatDuration(render.frames / fps)

  return (
    <div className="au-file-card">
      <div className="au-file-row">
        <div className="au-fi">
          <Icon name="film" size={18} />
        </div>
        <div className="au-fl">
          <small>成片文件</small>
          <strong>{render.filename || '成片.mp4'}</strong>
        </div>
        <div className="au-fr">
          {duration}
          <small>{render.frames} 帧</small>
        </div>
      </div>
      <div className="au-file-row">
        <div className="au-fi">
          <Icon name="subtitle" size={18} />
        </div>
        <div className="au-fl">
          <small>字幕</small>
          <strong>{apply ? `${apply.subtitle_lines} 条 · 只覆盖替换段` : '沿用上次出片'}</strong>
        </div>
        <div className="au-fr">
          已烧录<small>默认样式</small>
        </div>
      </div>
      <div className="au-file-row">
        <div className="au-fi">
          <Icon name="folder" size={18} />
        </div>
        <div className="au-fl">
          <small>保存位置</small>
          <strong title={output}>{output}</strong>
        </div>
        <div className="au-fr">
          <Icon name="folder" size={15} />
        </div>
      </div>
    </div>
  )
}
