/** 时间轴快捷键。焦点在输入框/文本域时全部让路。 */

import { useEffect } from 'react'
import { useEscapeKey } from '../../hooks/useEscapeKey'

export interface TimelineShortcutArgs {
  fps: number
  durationFrames: number
  currentFrame: number
  selectedIndex: number
  segmentCount: number
  onTogglePlay: () => void
  onSeekFrame: (frame: number) => void
  onStepSegment: (direction: -1 | 1) => void
  onNudgeSelected: (deltaFrames: number) => void
  onSplit: () => void
  onZoomIn: () => void
  onZoomOut: () => void
  onFit: () => void
  onToggleSnap: () => void
  onTogglePreview: () => void
  onEscape: () => void
}

function isEditable(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  if (!element) return false
  return element.tagName === 'INPUT' || element.tagName === 'TEXTAREA'
    || element.isContentEditable || element.tagName === 'SELECT'
}

function clampFrame(frame: number, total: number): number {
  return Math.min(Math.max(Math.round(frame), 0), Math.max(0, total))
}

export function useTimelineShortcuts(args: TimelineShortcutArgs): void {
  // 旧逻辑：焦点在输入框/文本域时 Esc 也让路；保留这个行为。
  useEscapeKey(true, args.onEscape, { ignoreEditable: true })
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (isEditable(event.target)) return
      const key = event.key
      if (key === ' ') {
        event.preventDefault()
        args.onTogglePlay()
        return
      }
      if (key === 'ArrowLeft' || key === 'ArrowRight') {
        event.preventDefault()
        const direction = key === 'ArrowLeft' ? -1 : 1
        if (event.altKey) {
          args.onNudgeSelected(direction)
          return
        }
        const step = event.shiftKey ? 5 : 1
        args.onSeekFrame(clampFrame(args.currentFrame + direction * step, args.durationFrames))
        return
      }
      if (key === 'ArrowUp' || key === 'ArrowDown') {
        event.preventDefault()
        args.onStepSegment(key === 'ArrowUp' ? -1 : 1)
        return
      }
      if (key === 'Home' || key === 'End') {
        event.preventDefault()
        args.onSeekFrame(key === 'Home' ? 0 : args.durationFrames)
        return
      }
      if ((event.ctrlKey || event.metaKey) && key.toLowerCase() === 'b') {
        event.preventDefault()
        args.onSplit()
        return
      }
      if (event.ctrlKey || event.metaKey) return
      if (key === '+' || key === '=') {
        args.onZoomIn()
        return
      }
      if (key === '-' || key === '_') {
        args.onZoomOut()
        return
      }
      if (event.shiftKey && key.toLowerCase() === 'z') {
        event.preventDefault()
        args.onFit()
        return
      }
      if (event.shiftKey && key.toLowerCase() === 'p') {
        event.preventDefault()
        args.onTogglePreview()
        return
      }
      if (key.toLowerCase() === 'n' && !event.shiftKey) {
        event.preventDefault()
        args.onToggleSnap()
        return
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [args])
}
