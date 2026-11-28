/** 字幕草稿与保存：草稿自动保存（防抖），所有写操作走共享的串行队列。 */

import { useCallback, useEffect, useMemo, useRef, useState, type MutableRefObject } from 'react'
import { exportSrt as requestExportSrt, importSrt as requestImportSrt } from '../../api/client'
import type { DetectedSubtitleLine } from '../../api/clientSubtitles'
import type { ProjectDetail, SubtitleLine, SubtitleStyleSpec } from '../../api/types'
import { downloadText, srtFilename } from '../../lib/download'
import { describeError } from '../../lib/errors'
import { DEFAULT_SUBTITLE_STYLE, sameSubtitleStyle } from '../../lib/subtitleStyle'
import { toast } from '../../lib/toast'
import type { BusyKind, EditorTab } from './editorModel'
import {
  addLine as addLineAt, addLineRange as addLineRangeAt, countEditedLines,
  deleteLine as deleteLineById, mergeDetectedLines, mergeWithPrevious,
  moveLine as moveLineBy, nudgeLineStart,
  oncePerTick, resizeLine as resizeLineAt, splitLineAtRatio, type SubtitleLineEdge,
} from './subtitleModel'
import { makeDraftEdits } from './subtitleDraftEdits'
import {
  EMPTY_SUBTITLE_SNAPSHOT, sameSubtitleSnapshot, saveSubtitlesNow, snapshotOfSubtitles,
  useFlushWhenHidden, useSubtitleAutosave, type SubtitleSnapshot, type TimelineWrites,
} from './subtitleAutosave'
import { useSubtitleHistory } from './useSubtitleHistory'

interface SubtitleDraftArgs {
  projectId: string
  project: ProjectDetail | null
  fps: number
  /** 时间轴总帧数：新增字幕的右边界。 */
  totalFrames: number
  activeTab: EditorTab
  busy: BusyKind
  busyRef: MutableRefObject<boolean>
  setBusy: (kind: BusyKind) => void
  setProject: (project: ProjectDetail) => void
  setBanner: (text: string) => void
  fail: (exc: unknown) => void
  writes: TimelineWrites
}

export function useSubtitleDraft(args: SubtitleDraftArgs) {
  const {
    projectId, project, fps, totalFrames, activeTab, busy, busyRef, setBusy, setProject, setBanner, fail,
    writes,
  } = args
  const [draftLines, setDraftLines] = useState<SubtitleLine[]>([])
  const [burnIn, setBurnIn] = useState(false)
  const [style, setStyle] = useState<SubtitleStyleSpec>(DEFAULT_SUBTITLE_STYLE)
  const [saved, setSaved] = useState<SubtitleSnapshot>(EMPTY_SUBTITLE_SNAPSHOT)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const subtitleHistory = useSubtitleHistory({
    lines: draftLines,
    style,
    burnIn,
    setLines: setDraftLines,
    setStyle,
    setBurnIn,
    busyRef,
    activeTab,
  })
  const { push: pushHistory, undo, redo, canUndo, canRedo } = subtitleHistory
  const draft = useMemo<SubtitleSnapshot>(
    () => ({ lines: draftLines, style, burnIn }),
    [burnIn, draftLines, style],
  )
  const dirty = useMemo(() => !sameSubtitleSnapshot(draft, saved), [draft, saved])
  const draftRef = useRef(draft)
  const savedRef = useRef(saved)
  const dirtyRef = useRef(dirty)
  const errorRef = useRef('')
  const seenRef = useRef<{ id: string; version: number } | null>(null)
  draftRef.current = draft
  savedRef.current = saved
  dirtyRef.current = dirty

  const applySaved = useCallback((snapshot: SubtitleSnapshot) => {
    savedRef.current = snapshot
    setSaved(snapshot)
  }, [])
  const rememberError = useCallback((message: string) => {
    errorRef.current = message
    setError(message)
  }, [])

  /** 自己的写回刷新工程时只换基线，别把还没保存的草稿冲掉。 */
  useEffect(() => {
    if (!project) return
    const seen = seenRef.current
    const first = !seen || seen.id !== project.id
    if (!first && seen.version === project.version) return
    seenRef.current = { id: project.id, version: project.version }
    const server = snapshotOfSubtitles(project.timeline)
    applySaved(server)
    if (first || !writes.isOwned(project.version)) {
      setDraftLines(server.lines)
      setStyle(server.style)
      setBurnIn(server.burnIn)
      rememberError('')
      return
    }
    if (dirtyRef.current) return
    setDraftLines(server.lines)
    setStyle(server.style)
    setBurnIn(server.burnIn)
  }, [applySaved, project, rememberError, writes])

  const editedCount = useMemo(
    () => countEditedLines(saved.lines, draftLines),
    [draftLines, saved.lines],
  )
  // 用户拖了样式滑杆但还没自动保存时，预览也要立刻按"手动样式"处理，
  // 否则 fit_width 会把刚放大的字号又缩回去，看起来像滑杆失灵。
  const styleEdited = useMemo(
    () => !sameSubtitleStyle(style, saved.style),
    [saved.style, style],
  )

  const saveNow = useCallback((): Promise<ProjectDetail | null> => saveSubtitlesNow({
    projectId,
    writes,
    draft: draftRef.current,
    saved: savedRef.current,
    onSaving: setSaving,
    onSaved: (snapshot) => {
      applySaved(snapshot)
      if (!errorRef.current) return
      rememberError('')
      setBanner('')
    },
    onProject: setProject,
    onFail: (exc) => {
      rememberError(describeError(exc))
      fail(exc)
    },
  }), [applySaved, fail, projectId, rememberError, setBanner, setProject, writes])

  // 生成/渲染期间别写时间轴（它们自己会写/读整份时间轴）；空镜写回在同一个队列里，可以排队等它。
  const blocked = busy === 'generate' || busy === 'render' || busy === 'apply'
  const flush = useCallback(() => {
    if (blocked) return Promise.resolve(writes.current())
    return writes.run(saveNow)
  }, [blocked, saveNow, writes])
  const draftKey = useMemo(() => JSON.stringify(draft), [draft])
  useSubtitleAutosave(draftKey, dirty, blocked, () => { void flush() })
  useFlushWhenHidden(flush, () => dirtyRef.current)

  // 改文字/样式/动画/花字都在同一个模块里（每个都要先压撤销栈再改草稿）。
  // 用 useMemo 保住函数引用不变，别让下游面板每次渲染都重挂。
  //
  // 多选批量改样式时，面板会在同一拍里对每条选中行各调一次 updateLineStyle；
  // 撤销栈按"同一拍=一步"收口（只压第一次），否则一次批量要撤销 N 次。
  // 保存本来就走自动保存防抖，N 次草稿改动合并成一次写入。
  const pushEditHistory = useMemo(() => oncePerTick(pushHistory), [pushHistory])
  const {
    changeText, updateStyle, resetStyle,
    updateLineAnimation, clearLineAnimation,
    updateLineHuazi, clearLineHuazi,
    updateLineHighlights,
    updateLineStyle,
  } = useMemo(() => makeDraftEdits(pushEditHistory, setDraftLines, setStyle),
    [pushEditHistory, setStyle])

  /** 改行的公共出口：算出来的下一份草稿为 null 表示这次按键无效，不进撤销栈。 */
  const editLines = useCallback((next: SubtitleLine[] | null) => {
    if (!next || busyRef.current) return
    pushHistory()
    // 同一拍里可能紧接着存字幕（比如框选批量删后马上写回空镜）：ref 必须先跟上，
    // 否则 saveNow 读到的还是删除前的草稿，把刚删掉的行又写回去
    draftRef.current = { ...draftRef.current, lines: next }
    setDraftLines(next)
  }, [busyRef, pushHistory])

  const nudgeStart = useCallback(
    (lineId: string, deltaSec: number) => {
      editLines(nudgeLineStart(draftLines, fps, lineId, deltaSec))
    },
    [draftLines, editLines, fps],
  )

  const moveLine = useCallback((lineId: string, deltaFrames: number) => {
    editLines(moveLineBy(draftLines, lineId, deltaFrames, totalFrames))
  }, [draftLines, editLines, totalFrames])

  const resizeLine = useCallback((lineId: string, edge: SubtitleLineEdge, frame: number) => {
    editLines(resizeLineAt(draftLines, lineId, edge, frame, totalFrames))
  }, [draftLines, editLines, totalFrames])

  const addLineRange = useCallback((startFrame: number, endFrame: number) => {
    editLines(addLineRangeAt(draftLines, startFrame, endFrame, totalFrames))
  }, [draftLines, editLines, totalFrames])

  const splitAtCursor = useCallback((lineId: string, ratio: number) => {
    editLines(splitLineAtRatio(draftLines, lineId, ratio))
  }, [draftLines, editLines])

  const mergePrev = useCallback((lineId: string) => {
    editLines(mergeWithPrevious(draftLines, lineId))
  }, [draftLines, editLines])

  const deleteLine = useCallback((lineId: string) => {
    if (draftLines.some((line) => line.id === lineId)) editLines(deleteLineById(draftLines, lineId))
  }, [draftLines, editLines])

  /** 批量删（框选）：一次改草稿；一条条删会每条都读到同一份旧草稿，只删掉最后一条。 */
  const deleteLines = useCallback((lineIds: string[]) => {
    const remove = new Set(lineIds)
    if (!draftLines.some((line) => remove.has(line.id))) return
    editLines(draftLines.filter((line) => !remove.has(line.id)))
  }, [draftLines, editLines])

  const addLine = useCallback((startFrame: number) => {
    editLines(addLineAt(draftLines, startFrame, totalFrames, fps))
  }, [draftLines, editLines, fps, totalFrames])

  /** 「识别当前空镜段字幕」写进草稿：只替换区间内旧行；一次编辑=一步撤销，自动保存照旧。 */
  const replaceRangeLines = useCallback((startFrame: number, endFrame: number,
    rows: DetectedSubtitleLine[]) => {
    const next = mergeDetectedLines(draftLines, startFrame, endFrame, rows, totalFrames)
    if (!next) return
    editLines(next)
  }, [draftLines, editLines, totalFrames])

  const toggleBurnIn = useCallback(() => {
    pushHistory()
    setBurnIn((value) => !value)
  }, [pushHistory])

  const applyImported = useCallback((nextProject: ProjectDetail) => {
    const snapshot = snapshotOfSubtitles(nextProject.timeline)
    pushHistory()
    setDraftLines(snapshot.lines)
    setStyle(snapshot.style)
    setBurnIn(snapshot.burnIn)
    applySaved(snapshot)
    writes.apply(nextProject)
    setProject(nextProject)
    rememberError('')
  }, [applySaved, pushHistory, rememberError, setProject, writes])

  const importSrt = useCallback(async (content: string) => {
    if (busyRef.current) return
    busyRef.current = true
    setBusy('import')
    try {
      await writes.run(async () => {
        const latest = writes.current()
        if (!latest) return
        const result = await requestImportSrt(projectId, latest.version, content)
        const next: ProjectDetail = {
          ...latest,
          version: result.version,
          timeline: { ...latest.timeline, subtitles: { ...latest.timeline.subtitles, lines: result.lines } },
        }
        applyImported(next)
        const suffix = result.warnings.length > 0 ? `（${result.warnings.join('；')}）` : ''
        toast('ok', `已导入 ${result.lines.length} 条字幕${suffix}`)
      })
    } catch (exc) {
      fail(exc)
    } finally {
      busyRef.current = false
      setBusy('')
    }
  }, [applyImported, busyRef, fail, projectId, setBusy, writes])

  const exportSrt = useCallback(async () => {
    if (!project || busyRef.current) return
    busyRef.current = true
    setBusy('export')
    try {
      const text = await requestExportSrt(projectId)
      downloadText(srtFilename(project.title, projectId), text)
      toast('ok', 'SRT 已导出')
    } catch (exc) {
      fail(exc)
    } finally {
      busyRef.current = false
      setBusy('')
    }
  }, [busyRef, fail, project, projectId, setBusy])

  const save = useCallback(() => {
    void flush()
  }, [flush])

  return {
    draftLines,
    burnIn,
    style,
    dirty,
    styleEdited,
    editedCount,
    saving,
    error,
    flush,
    saveNow,
    persist: flush,
    changeText,
    updateStyle,
    resetStyle,
    updateLineAnimation,
    clearLineAnimation,
    updateLineHuazi,
    clearLineHuazi,
    updateLineHighlights,
    updateLineStyle,
    nudgeStart,
    moveLine,
    resizeLine,
    addLineRange,
    splitAtCursor,
    mergePrev,
    deleteLine,
    deleteLines,
    addLine,
    replaceRangeLines,
    importSrt,
    exportSrt,
    undo,
    redo,
    canUndo,
    canRedo,
    toggleBurnIn,
    save,
  }
}
