/** 字幕草稿的撤销/重做：只恢复本地 lines/style/burnIn（动画在 lines 里），不自动写后端。 */

import { useCallback, useEffect, useRef, useState, type MutableRefObject } from 'react'
import type { SubtitleLine, SubtitleStyleSpec } from '../../api/types'
import type { EditorTab } from './editorModel'
import { useHistoryShortcuts } from './useHistoryShortcuts'
import {
  pushSnapshot, takeRedo, takeUndo, type SubtitleSnapshot,
} from './subtitleHistory'

interface SubtitleHistoryArgs {
  lines: SubtitleLine[]
  style: SubtitleStyleSpec
  burnIn: boolean
  setLines: (lines: SubtitleLine[]) => void
  setStyle: (style: SubtitleStyleSpec) => void
  setBurnIn: (burnIn: boolean) => void
  busyRef: MutableRefObject<boolean>
  activeTab: EditorTab
}

export interface SubtitleHistory {
  push: () => void
  undo: () => void
  redo: () => void
  canUndo: boolean
  canRedo: boolean
}

export function useSubtitleHistory(args: SubtitleHistoryArgs): SubtitleHistory {
  const { lines, style, burnIn, setLines, setStyle, setBurnIn, busyRef, activeTab } = args
  const pastRef = useRef<SubtitleSnapshot[]>([])
  const futureRef = useRef<SubtitleSnapshot[]>([])
  const snapshotRef = useRef<SubtitleSnapshot>({ lines, style, burnIn })
  const [, setVersion] = useState(0)
  const bump = useCallback(() => setVersion((value) => value + 1), [])

  useEffect(() => {
    snapshotRef.current = { lines, style, burnIn }
  }, [lines, style, burnIn])

  const push = useCallback(() => {
    pastRef.current = pushSnapshot(pastRef.current, snapshotRef.current)
    futureRef.current = []
    bump()
  }, [bump])

  const apply = useCallback((snapshot: SubtitleSnapshot) => {
    snapshotRef.current = snapshot
    setLines(snapshot.lines)
    setStyle(snapshot.style)
    setBurnIn(snapshot.burnIn)
  }, [setBurnIn, setLines, setStyle])

  const undo = useCallback(() => {
    if (busyRef.current) return
    const step = takeUndo(pastRef.current, futureRef.current, snapshotRef.current)
    if (!step) return
    pastRef.current = step.past
    futureRef.current = step.future
    apply(step.snapshot)
    bump()
  }, [apply, bump, busyRef])

  const redo = useCallback(() => {
    if (busyRef.current) return
    const step = takeRedo(pastRef.current, futureRef.current, snapshotRef.current)
    if (!step) return
    pastRef.current = step.past
    futureRef.current = step.future
    apply(step.snapshot)
    bump()
  }, [apply, bump, busyRef])

  useHistoryShortcuts(activeTab === 'subtitles', undo, redo)

  return {
    push,
    undo,
    redo,
    canUndo: pastRef.current.length > 0,
    canRedo: futureRef.current.length > 0,
  }
}
