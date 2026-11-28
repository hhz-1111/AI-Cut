/** Delete 删选中的字幕块/空镜块/框选内容。输入框里不拦；Mac 主删除键报 Backspace，两个都认。 */

import { useEffect } from 'react'
import type { MarqueeSelection } from './useTimelineMarquee'

export interface DeleteSelection {
  selectedLineId: string | null
  segmentArmed: boolean
  canOperate: boolean
  selectedIndex: number
  /** 框选结果：有块命中先批量删块；只有原片时间范围时走删段。 */
  marquee?: MarqueeSelection | null
}

export interface DeleteActions {
  onDeleteLine: (lineId: string) => void
  onDeleteInterval: (index: number) => void
  clearLine: () => void
  clearSegment: () => void
  /** 批量删框内的空镜区间 + 字幕行（成片时长不变）。 */
  onDeleteMarquee?: () => void
  /** 删掉框选的原片时间范围（会改 clips，成片变短）。 */
  onDeleteRange?: (startFrame: number, endFrame: number) => void
}

function isEditableTarget(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  if (!element) return false
  return element.tagName === 'INPUT' || element.tagName === 'TEXTAREA' || element.isContentEditable
}

function isDeleteKey(event: KeyboardEvent): boolean {
  if (event.ctrlKey || event.metaKey || event.altKey) return false
  return event.key === 'Delete' || event.key === 'Backspace'
}

export function useTimelineDeleteKey(selection: DeleteSelection, actions: DeleteActions): void {
  const { selectedLineId, segmentArmed, canOperate, selectedIndex, marquee } = selection
  const {
    onDeleteLine, onDeleteInterval, clearLine, clearSegment, onDeleteMarquee, onDeleteRange,
  } = actions
  const hasItems = Boolean(marquee && (marquee.segments.length > 0 || marquee.lines.length > 0))
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (isEditableTarget(event.target) || !isDeleteKey(event)) return
      // 框选优先：框里框着什么就删什么，不去动单块选中
      if (hasItems) {
        event.preventDefault()
        onDeleteMarquee?.()
        return
      }
      if (marquee?.range) {
        event.preventDefault()
        onDeleteRange?.(marquee.range.startFrame, marquee.range.endFrame)
        return
      }
      if (selectedLineId) {
        event.preventDefault()
        onDeleteLine(selectedLineId)
        clearLine()
        return
      }
      if (!segmentArmed || !canOperate) return
      event.preventDefault()
      onDeleteInterval(selectedIndex)
      clearSegment()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [selectedLineId, segmentArmed, canOperate, selectedIndex, marquee, hasItems,
    onDeleteLine, onDeleteInterval, clearLine, clearSegment, onDeleteMarquee, onDeleteRange])
}
