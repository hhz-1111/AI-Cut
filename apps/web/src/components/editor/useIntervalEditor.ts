/**
 * 区间编辑状态：本地区间 + 撤销栈 + 写回（POST broll-intervals）。
 * 写回前先 flush 字幕、拿最新版本当乐观锁 base；两者共用串行队列，不会互相踩版本。
 * 方向键连续微调合并成 200ms 一次写回（`lib/nudgeBatch.ts`）；keyup/切页前 flush 不丢最后一次。
 */
import { useCallback, useEffect, useMemo, useRef, useState, type MutableRefObject } from 'react'
import { getProject, saveBrollIntervals } from '../../api/client'
import type { MatchPlan, MaterialItem, ProjectDetail } from '../../api/types'
import { describeError } from '../../lib/errors'
import { createNudgeBatch } from '../../lib/nudgeBatch'
import { toast } from '../../lib/toast'
import {
  aiIntervals, applyIntervalMeta, hasMissingAssets, intervalsFromProject, pendingIntervals,
  sameIntervals, snapFramesOf, toPayload,
  type EditorInterval, type IntervalMaterialMeta,
} from './intervalModel'
import { useHistoryShortcuts } from './useHistoryShortcuts'
import { useNudgeFlush } from './useNudgeFlush'
import {
  addInterval, canMergeNext, keepInterval, mergeNextInterval, moveIntervalBy, previewBoundary,
  removeInterval, restoreIntervalAi, setIntervalAsset, setIntervalSourceIn, splitInterval,
  unkeepInterval,
} from './intervalEdit'
import type { TimelineWrites } from './subtitleAutosave'

const HISTORY_LIMIT = 30

/**
 * 字幕轨独立（P2）：区间写回一律传 fixed，后端**一个字都不动字幕**（不夹紧、不平移、不删、不补）。
 * 预览/出片的字幕可见性由 brolls 并集决定（后端 T21），所以保留/缩短再恢复时字幕会自动重新出现。
 */
const SUBTITLES_MODE: 'fixed' = 'fixed'

/** 区间撤销栈一步：只存区间。字幕有自己独立的草稿撤销栈，区间撤销不再回写字幕快照。 */
interface HistoryStep {
  intervals: EditorInterval[]
}

interface IntervalEditorArgs {
  projectId: string
  project: ProjectDetail | null
  plan: MatchPlan | null
  writes: TimelineWrites
  /** 队列里的"立刻存字幕"；写回空镜之前必须先把字幕落到时间轴。 */
  saveSubtitlesNow: () => Promise<ProjectDetail | null>
  busyRef: MutableRefObject<boolean>
  setProject: (project: ProjectDetail) => void
  setBanner: (text: string) => void
  fail: (exc: unknown) => void
  onSelect: (index: number) => void
  subtitleTab: boolean
  /** 工程帧率：拆段时把左段的工程帧数换成素材帧数（右段入点要往后挪）。 */
  projectFps: number
}

export interface IntervalEditor {
  intervals: EditorInterval[]
  /** 区间正在写回后端（不阻塞继续操作，只显示"保存中"）。 */
  saving: boolean
  /** 最近一次写回失败了，等用户重试。 */
  error: string
  /** 还没选素材的区间数：这些区间写不进后端，顶栏要标"未保存"。 */
  pendingCount: number
  canUndo: boolean
  canRedo: boolean
  beginBoundaryDrag: () => void
  previewBoundaryAt: (index: number, side: 'start' | 'end', frame: number) => void
  commitBoundary: () => void
  /** 整段拖动：按下时记基线，拖动中只预览，松手写回一次。 */
  beginMove: (index: number) => void
  previewMove: (index: number, deltaFrames: number) => void
  commitMove: () => void
  /** 方向键微调：连续按键合并成 200ms 一个撤销/写回窗口（keyup 立刻 flush）。 */
  nudgeInterval: (index: number, deltaFrames: number) => void
  addRange: (startFrame: number, endFrame: number) => void
  splitAt: (index: number, frame: number) => void
  mergeNext: (index: number) => void
  deleteInterval: (index: number) => void
  keep: (index: number) => void
  unkeep: (index: number) => void
  chooseMaterial: (material: MaterialItem, index: number) => void
  restoreOne: (index: number) => void
  restoreAll: () => void
  undo: () => void
  redo: () => void
  retry: () => void
  /** 重选时段：只改素材入点，一次撤销。 */
  reselectSourceIn: (index: number, srcInFrame: number) => void
  /** 素材 meta 到了补进区间（只补 srcFps/frames，不动几何/入点，不进撤销栈）。 */
  applyMaterialMeta: (meta: Record<string, IntervalMaterialMeta>) => void
}

export function useIntervalEditor(args: IntervalEditorArgs): IntervalEditor {
  const {
    projectId, project, plan, writes, saveSubtitlesNow,
    busyRef, setProject, setBanner, fail, onSelect, subtitleTab, projectFps,
  } = args
  const [intervals, setIntervals] = useState<EditorInterval[]>([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [past, setPast] = useState<HistoryStep[]>([])
  const [future, setFuture] = useState<HistoryStep[]>([])
  const intervalsRef = useRef<EditorInterval[]>([])
  const dragBaseRef = useRef<EditorInterval[] | null>(null)
  const moveBaseRef = useRef<EditorInterval[] | null>(null)
  const lastSeenRef = useRef<{ id: string; version: number } | null>(null)
  const pendingRef = useRef<{ intervals: EditorInterval[] } | null>(null)
  /** 素材 fps/总帧数（meta 到了才有）：每次换区间都顺手补上，不进撤销栈。 */
  const metaRef = useRef<Record<string, IntervalMaterialMeta>>({})

  const durationFrames = project?.timeline.duration_frames || plan?.total_frames || 0
  const snapFrames = useMemo(() => snapFramesOf(plan), [plan])

  const replaceIntervals = useCallback((next: EditorInterval[]) => {
    const enriched = applyIntervalMeta(next, metaRef.current) ?? next
    intervalsRef.current = enriched
    setIntervals(enriched)
  }, [])

  const pendingCount = useMemo(() => pendingIntervals(intervals).length, [intervals])

  useEffect(() => {
    if (!project) return
    const seen = lastSeenRef.current
    const first = !seen || seen.id !== project.id
    if (!first && seen.version === project.version) return
    lastSeenRef.current = { id: project.id, version: project.version }
    // 自己写出来的版本（字幕自动保存/空镜写回）刷新工程时，不要把本地区间重建掉。
    if (!first && writes.isOwned(project.version)) return
    replaceIntervals(intervalsFromProject(plan, project.timeline))
    setPast([])
    setFuture([])
    dragBaseRef.current = null
  }, [plan, project, replaceIntervals, writes])

  const pushHistory = useCallback((snapshot: EditorInterval[]) => {
    setPast((prev) => [...prev, { intervals: snapshot }].slice(-HISTORY_LIMIT))
    setFuture([])
  }, [])

  const nudgeBatch = useMemo(() => createNudgeBatch(), [])

  const commit = useCallback(async (next: EditorInterval[]) => {
    // 待选素材的区间写不进后端（接口不收空 asset_id）。这时候发写回 = 把这段静默丢掉，
    // 所以先拦下、本地保留，等用户选完素材再一起写。
    const pending = pendingIntervals(next).length
    if (pending > 0) {
      setBanner(`有 ${pending} 段空镜还没选素材，先选素材才会保存；现在的改动只留在页面上，刷新会丢`)
      return
    }
    if (!writes.current()) return
    // 上一次写回还没回来：只记最新的一份，回来后接着写，避免快速操作被丢掉。
    if (busyRef.current) {
      pendingRef.current = { intervals: next }
      return
    }
    busyRef.current = true
    setSaving(true)
    let failed = false
    try {
      await writes.run(async () => {
        const base = await saveSubtitlesNow()
        if (!base) {
          // 字幕没存上（错误已经显示在顶栏），空镜别带着旧版本硬写。
          failed = true
          setError('字幕还没保存成功，空镜改动没有写回；点顶栏「保存失败」重试')
          return
        }
        // 字幕轨独立：只写 brolls，字幕数据一个字段都不传（fixed = 后端原样保留）。
        const body = { version: base.version, intervals: toPayload(next),
                       subtitles_mode: SUBTITLES_MODE }
        const result = await saveBrollIntervals(projectId, body)
        const fresh = await getProject(projectId)
        writes.apply(fresh)
        setProject(fresh)
        setError('')
        if (result.warnings.length > 0) {
          setBanner(result.warnings.join('；'))
          toast('info', result.warnings[0])
        } else {
          setBanner('')
        }
      })
    } catch (exc) {
      failed = true
      setError(describeError(exc))
      fail(exc)
    } finally {
      busyRef.current = false
      setSaving(false)
      const pending = pendingRef.current
      pendingRef.current = null
      if (pending && !failed) void commit(pending.intervals)
    }
  }, [busyRef, fail, projectId, saveSubtitlesNow, setBanner, setProject, writes])

  const applyOperation = useCallback((next: EditorInterval[]) => {
    nudgeBatch.flush()
    pushHistory(intervalsRef.current)
    replaceIntervals(next)
    void commit(next)
  }, [commit, nudgeBatch, pushHistory, replaceIntervals])

  const applyLocal = useCallback((next: EditorInterval[]) => {
    pushHistory(intervalsRef.current)
    replaceIntervals(next)
  }, [pushHistory, replaceIntervals])

  const undo = useCallback(() => {
    if (past.length === 0) return
    const step = past[past.length - 1]
    const current = intervalsRef.current
    setPast(past.slice(0, -1))
    setFuture([{ intervals: current }, ...future].slice(0, HISTORY_LIMIT))
    replaceIntervals(step.intervals)
    void commit(step.intervals)
  }, [commit, future, past, replaceIntervals])

  const redo = useCallback(() => {
    if (future.length === 0) return
    const step = future[0]
    const current = intervalsRef.current
    setPast([...past, { intervals: current }].slice(-HISTORY_LIMIT))
    setFuture(future.slice(1))
    replaceIntervals(step.intervals)
    void commit(step.intervals)
  }, [commit, future, past, replaceIntervals])

  const retry = useCallback(() => {
    void commit(intervalsRef.current)
  }, [commit])

  useHistoryShortcuts(!subtitleTab, undo, redo)

  const beginBoundaryDrag = useCallback(() => {
    nudgeBatch.flush()
    dragBaseRef.current = intervalsRef.current
  }, [nudgeBatch])

  const previewBoundaryAt = useCallback((index: number, side: 'start' | 'end', frame: number) => {
    const base = dragBaseRef.current ?? intervalsRef.current
    replaceIntervals(previewBoundary(base, index, side, frame, { durationFrames, snapFrames }))
  }, [durationFrames, replaceIntervals, snapFrames])

  const commitBoundary = useCallback(() => {
    const base = dragBaseRef.current
    dragBaseRef.current = null
    if (!base) return
    const current = intervalsRef.current
    if (sameIntervals(base, current)) return
    pushHistory(base)
    void commit(current)
  }, [commit, pushHistory])

  const beginMove = useCallback((index: number) => {
    if (!intervalsRef.current[index]) return
    nudgeBatch.flush()
    moveBaseRef.current = intervalsRef.current
  }, [nudgeBatch])

  const previewMove = useCallback((index: number, deltaFrames: number) => {
    const base = moveBaseRef.current ?? intervalsRef.current
    replaceIntervals(moveIntervalBy(base, index, deltaFrames, durationFrames))
  }, [durationFrames, replaceIntervals])

  const nudgeInterval = useCallback((index: number, deltaFrames: number) => {
    const current = intervalsRef.current
    const next = moveIntervalBy(current, index, deltaFrames, durationFrames)
    if (next === current) return
    // 连续微调只在窗口第一下压撤销栈：undo 一步回到连续微调之前（有意改粒度）
    if (nudgeBatch.begin()) pushHistory(current)
    replaceIntervals(next)
    nudgeBatch.schedule(() => { void commit(intervalsRef.current) })
  }, [commit, durationFrames, nudgeBatch, pushHistory, replaceIntervals])

  useNudgeFlush(nudgeBatch)

  const commitMove = useCallback(() => {
    const base = moveBaseRef.current
    moveBaseRef.current = null
    if (!base) return
    const current = intervalsRef.current
    if (sameIntervals(base, current)) return
    pushHistory(base)
    void commit(current)
  }, [commit, pushHistory])

  const addRange = useCallback((startFrame: number, endFrame: number) => {
    const next = addInterval(intervalsRef.current, startFrame, endFrame)
    if (!next) {
      toast('info', '这里放不下新区间：至少 8 帧，且不能和已有区间重叠')
      return
    }
    const created = next.find((row) => !intervalsRef.current.some((old) => old.id === row.id))
    applyLocal(next)
    if (created) onSelect(next.indexOf(created))
    toast('info', '已新增一段空镜区间：请从右侧素材面板选素材，选好前只在本地、不会保存')
  }, [applyLocal, onSelect])

  // 区间操作全部只改 brolls：字幕数据一个字都不动（fixed）。
  const splitAt = useCallback((index: number, frame: number) => {
    const next = splitInterval(intervalsRef.current, index, frame, projectFps)
    if (!next) {
      toast('info', '拆分点离边界太近：两段都至少 8 帧')
      return
    }
    applyOperation(next)
    onSelect(index)
  }, [applyOperation, onSelect, projectFps])

  const mergeNext = useCallback((index: number) => {
    if (!canMergeNext(intervalsRef.current, index)) return
    const next = mergeNextInterval(intervalsRef.current, index)
    if (!next) return
    applyOperation(next)
    onSelect(index)
  }, [applyOperation, onSelect])

  const deleteInterval = useCallback((index: number) => {
    const next = removeInterval(intervalsRef.current, index)
    if (next === intervalsRef.current) return
    applyOperation(next)
    onSelect(Math.max(0, index - 1))
  }, [applyOperation, onSelect])

  const keep = useCallback((index: number) => {
    applyOperation(keepInterval(intervalsRef.current, index))
  }, [applyOperation])
  const unkeep = useCallback((index: number) => {
    const next = unkeepInterval(intervalsRef.current, index)
    if (hasMissingAssets(next)) {
      applyLocal(next)
      toast('info', '这一段已恢复替换，请先选素材再写回')
      return
    }
    applyOperation(next)
  }, [applyLocal, applyOperation])

  const chooseMaterial = useCallback((material: MaterialItem, index: number) => {
    applyOperation(setIntervalAsset(intervalsRef.current, index, material))
  }, [applyOperation])

  const reselectSourceIn = useCallback((index: number, srcInFrame: number) => {
    const next = setIntervalSourceIn(intervalsRef.current, index, srcInFrame)
    if (!next) return
    applyOperation(next)
  }, [applyOperation])

  const applyMaterialMeta = useCallback((meta: Record<string, IntervalMaterialMeta>) => {
    metaRef.current = { ...metaRef.current, ...meta }
    replaceIntervals(intervalsRef.current)
  }, [replaceIntervals])

  const restoreOne = useCallback((index: number) => {
    const next = restoreIntervalAi(intervalsRef.current, index, plan)
    if (next === intervalsRef.current) {
      toast('info', '这一段找不到可恢复的 AI 区间')
      return
    }
    applyOperation(next)
  }, [applyOperation, plan])

  const restoreAll = useCallback(() => {
    if (!plan) return
    applyOperation(aiIntervals(plan))
  }, [applyOperation, plan])

  return {
    intervals,
    saving,
    error,
    pendingCount,
    canUndo: past.length > 0,
    canRedo: future.length > 0,
    beginBoundaryDrag,
    previewBoundaryAt,
    commitBoundary,
    beginMove,
    previewMove,
    commitMove,
    nudgeInterval,
    addRange,
    splitAt,
    mergeNext,
    deleteInterval,
    keep,
    unkeep,
    chooseMaterial,
    restoreOne,
    restoreAll,
    undo,
    redo,
    retry,
    reselectSourceIn,
    applyMaterialMeta,
  }
}
