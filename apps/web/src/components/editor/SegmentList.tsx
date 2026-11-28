/** 左栏空镜区间列表：紧凑行 + 右键菜单（行内不再露操作按钮）。 */

import { useCallback, useState } from 'react'
import type { SegmentView } from './editorModel'
import { canSplitAt } from './intervalEdit'
import { SegmentContextMenu, type SegmentMenuState } from './SegmentContextMenu'
import { SegmentRow } from './SegmentRow'

export interface SegmentListProps {
  segments: SegmentView[]
  busy: boolean
  canOperate: boolean
  canRestore: boolean
  mergeEnabled: boolean[]
  selectedIndex: number
  playheadFrame: number
  /** 审核台：已通过的段数 + 判段函数 + 点小圆点切换。 */
  reviewedCount: number
  isReviewed: (segment: SegmentView) => boolean
  onToggleReviewed: (segment: SegmentView) => void
  onSelect: (index: number) => void
  onSplit: (index: number) => void
  onMerge: (index: number) => void
  onDelete: (index: number) => void
  onKeep: (index: number) => void
  onUnkeep: (index: number) => void
  onRestore: (index: number) => void
  onChooseMaterial: (index: number) => void
  /** 空镜行右键「识别当前空镜段字幕」：有源片、非数字人才让点。 */
  canDetectSubtitles: boolean
  detectingIndex: number | null
  onDetectSubtitles: (index: number) => void
}

export function SegmentList(props: SegmentListProps) {
  const { segments, busy, canOperate, canRestore, mergeEnabled, selectedIndex, playheadFrame } = props
  const [menu, setMenu] = useState<SegmentMenuState | null>(null)
  const closeMenu = useCallback(() => setMenu(null), [])

  const openMenu = (index: number, x: number, y: number) => {
    if (!canOperate) return
    setMenu({ index, x, y })
  }
  const run = (action: (index: number) => void) => () => {
    if (menu) action(menu.index)
  }
  const segment = menu ? segments.find((row) => row.index === menu.index) ?? null : null
  const allReviewed = segments.length > 0 && props.reviewedCount >= segments.length

  return (
    <div className="ed-card ed-seg-list">
      <div className="ed-seg-head">
        <h3>空镜区间</h3>
        <span
          className={allReviewed ? 'ed-seg-review-count done' : 'ed-seg-review-count'}
          title="J/K 上/下段 · F 通过并跳下一段 · Enter 换素材 · 空格播这一段"
        >
          已通过 {props.reviewedCount}/{segments.length}
        </span>
      </div>
      <div className="ed-seg-scroll">
        {segments.map((row) => (
          <SegmentRow
            key={row.index}
            segment={row}
            selected={row.index === selectedIndex}
            reviewed={props.isReviewed(row)}
            onSelect={() => props.onSelect(row.index)}
            onMenu={(x, y) => openMenu(row.index, x, y)}
            onToggleReviewed={() => props.onToggleReviewed(row)}
          />
        ))}
      </div>
      <SegmentContextMenu
        menu={menu}
        busy={busy}
        kept={segment?.kept ?? false}
        canSplit={Boolean(segment && canSplitAt(segment, playheadFrame))}
        canMerge={segment ? mergeEnabled[segment.index] ?? false : false}
        canRestore={Boolean(segment && canRestore && !segment.kept)}
        canDetect={Boolean(segment && props.canDetectSubtitles && !segment.kept)}
        detecting={props.detectingIndex !== null && menu?.index === props.detectingIndex}
        onClose={closeMenu}
        onChooseMaterial={run(props.onChooseMaterial)}
        onKeep={run(props.onKeep)}
        onUnkeep={run(props.onUnkeep)}
        onRestore={run(props.onRestore)}
        onSplit={run(props.onSplit)}
        onMerge={run(props.onMerge)}
        onDelete={run(props.onDelete)}
        onDetectSubtitles={run(props.onDetectSubtitles)}
      />
    </div>
  )
}
