/** 字幕草稿快照栈的纯操作：push / undo / redo，上限 50。 */

import type { SubtitleLine, SubtitleStyleSpec } from '../../api/types'

export interface SubtitleSnapshot {
  lines: SubtitleLine[]
  style: SubtitleStyleSpec
  burnIn: boolean
}

export const SUBTITLE_HISTORY_LIMIT = 50

export function pushSnapshot(
  past: SubtitleSnapshot[],
  snapshot: SubtitleSnapshot,
): SubtitleSnapshot[] {
  return [...past, snapshot].slice(-SUBTITLE_HISTORY_LIMIT)
}

export interface HistoryStep {
  past: SubtitleSnapshot[]
  future: SubtitleSnapshot[]
  snapshot: SubtitleSnapshot
}

export function takeUndo(
  past: SubtitleSnapshot[],
  future: SubtitleSnapshot[],
  current: SubtitleSnapshot,
): HistoryStep | null {
  if (past.length === 0) return null
  return {
    past: past.slice(0, -1),
    future: [current, ...future].slice(0, SUBTITLE_HISTORY_LIMIT),
    snapshot: past[past.length - 1],
  }
}

export function takeRedo(
  past: SubtitleSnapshot[],
  future: SubtitleSnapshot[],
  current: SubtitleSnapshot,
): HistoryStep | null {
  if (future.length === 0) return null
  return {
    past: [...past, current].slice(-SUBTITLE_HISTORY_LIMIT),
    future: future.slice(1),
    snapshot: future[0],
  }
}
