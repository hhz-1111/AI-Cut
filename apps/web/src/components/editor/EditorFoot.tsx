import { formatTimecode } from '../../lib/format'
import type { BusyKind, EditorMode } from './editorModel'
import { Icon } from '../ui/Icon'

export interface EditorFootProps {
  mode: EditorMode
  busy: BusyKind
  totalReplacedSec: number
  keptCount: number
  loopWarningCount: number
  subtitleCount: number
  editedCount: number
  /** 已有同版本成片，主按钮变成「下载成片」，不再重新渲染。 */
  reuseOutput: boolean
  onRestore: () => void
  onExport: () => void
}

function FootStats(props: EditorFootProps) {
  const { totalReplacedSec, keptCount, loopWarningCount, subtitleCount, editedCount } = props
  return (
    <>
      <span className="ed-foot-info">
        <Icon name="clock" size={15} />
        总时长不变 · <b>{formatTimecode(totalReplacedSec)}</b> 已替换
      </span>
      {keptCount > 0 && (
        <span className="ed-foot-info">
          保留 <b>{keptCount}</b> 段原空镜
        </span>
      )}
      {loopWarningCount > 0 && (
        <span className="warn-chip">
          <Icon name="warning" />
          {loopWarningCount} 段素材偏短，会循环播放
        </span>
      )}
      <span className="ed-foot-info">
        <Icon name="subtitle" size={15} />
        <b>{subtitleCount}</b> 条字幕 · 已改 {editedCount} 条
      </span>
    </>
  )
}

export function EditorFoot(props: EditorFootProps) {
  const { mode, busy, reuseOutput, onRestore, onExport } = props
  return (
    <div className="ed-foot">
      <FootStats {...props} />
      <span className="spacer" />
      {mode === 'plan' && (
        <button type="button" className="btn btn-ghost btn-sm" onClick={onRestore} disabled={busy !== ''}>
          全部恢复 AI 方案
        </button>
      )}
      <button type="button" className="btn btn-primary" disabled={busy !== ''} onClick={onExport}>
        <Icon name="download" />
        {busy === 'render' ? '渲染中…' : reuseOutput ? '下载成片' : '导出视频'}
      </button>
    </div>
  )
}
