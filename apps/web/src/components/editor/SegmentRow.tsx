/**
 * 左栏一行空镜区间：缩略图 + 素材名 + 空镜标签 + 区间时长（如 2.3s）。
 * 状态、循环次数、字幕句数不进列表（主图只要这几样），全部塞进 hover title；
 * 拆分/合并/保留/恢复 AI 收进右键菜单（SegmentContextMenu）。
 */

import { leafOf } from '../../lib/categoryTree'
import { formatTimecode } from '../../lib/format'
import { chipClassOf, type SegmentView } from './editorModel'

export interface SegmentRowProps {
  segment: SegmentView
  selected: boolean
  /** 审核台：这一段是不是已经人工看过了。 */
  reviewed: boolean
  onSelect: () => void
  /** 右键位置交回列表，由列表决定开哪一段的菜单。 */
  onMenu: (x: number, y: number) => void
  onToggleReviewed: () => void
}

function statusLabel(segment: SegmentView): string {
  if (segment.kept) return '保留原空镜'
  if (segment.missingAsset) return '还没选素材'
  if (segment.origin === 'manual') return '手动添加'
  if (segment.origin === 'merged') return '已合并'
  if (segment.origin === 'adjusted') return '已调整'
  return 'AI 规划'
}

function currentLabel(segment: SegmentView): string {
  if (segment.missingAsset) return '待选素材'
  return segment.filename || '还没选素材'
}

function titleOf(segment: SegmentView): string {
  const parts = [
    `${formatTimecode(segment.startSec)} – ${formatTimecode(segment.endSec)}`,
    statusLabel(segment),
    !segment.kept && segment.loopCount > 1 ? `素材偏短，会循环 ${segment.loopCount} 次` : '',
    segment.lines !== null ? `这一段 ${segment.lines} 句字幕` : '',
  ]
  return parts.filter(Boolean).join(' · ')
}

function rowClass(segment: SegmentView, selected: boolean): string {
  const classes = ['ed-seg-row']
  if (segment.kept) classes.push('skip')
  if (segment.missingAsset) classes.push('missing')
  if (selected) classes.push('sel')
  return classes.join(' ')
}

export function SegmentRow(props: SegmentRowProps) {
  const { segment, selected } = props
  const category = segment.category || segment.categoryShort
  const chipText = segment.categoryShort || leafOf(segment.category)
  const durationText = `${(segment.endSec - segment.startSec).toFixed(1)}s`
  return (
    <div
      className={rowClass(segment, selected)}
      title={titleOf(segment)}
      onClick={props.onSelect}
      onContextMenu={(event) => {
        event.preventDefault()
        props.onMenu(event.clientX, event.clientY)
      }}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') props.onSelect()
      }}
    >
      <span
        className="ed-th"
        style={segment.thumbUrl ? { backgroundImage: `url("${segment.thumbUrl}")` } : undefined}
      >
        <button
          type="button"
          className={props.reviewed ? 'ed-seg-review on' : 'ed-seg-review'}
          title={props.reviewed
            ? `第 ${segment.index + 1} 段已通过；点一下改回未看`
            : `第 ${segment.index + 1} 段还没看；点一下标记通过`}
          aria-label={props.reviewed ? '已通过，点一下改回未看' : '未看，点一下标记通过'}
          aria-pressed={props.reviewed}
          onClick={(event) => {
            event.stopPropagation()
            props.onToggleReviewed()
          }}
        >
          {props.reviewed ? '✓' : ''}
        </button>
      </span>
      <strong className="ed-seg-name">{currentLabel(segment)}</strong>
      {chipText && (
        <span className={`chip ${chipClassOf(segment.index)}`} title={category}>
          {chipText}
        </span>
      )}
      <span className="ed-seg-dur" title="区间时长">{durationText}</span>
    </div>
  )
}
