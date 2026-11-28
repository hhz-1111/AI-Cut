/**
 * 手动编辑页的状态机：以空镜区间（interval）为唯一手动编辑真相源。
 * 字幕自动保存和空镜写回共用同一条时间轴写队列，动作完成才写回一次。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, getProjectPlan } from '../api/client'
import type { MaterialItem } from '../api/types'
import {
  buildIntervalSegments, durationFramesOf, fpsOf, hasTimelineContent, sourceAssetOf, totalSecOf,
  type BusyKind, type EditorMode, type EditorTab, type SegmentView,
} from '../components/editor/editorModel'
import { canMergeNext } from '../components/editor/intervalEdit'
import { buildStripBlocks, type StripBlock } from '../components/editor/stripModel'
import { useEditorApply } from '../components/editor/useEditorApply'
import { useAudioTracks } from '../components/editor/useEditorAudio'
import { useDetectSubtitles } from '../components/editor/useDetectSubtitles'
import { useIntervalEditor } from '../components/editor/useIntervalEditor'
import { useMaterialMeta } from '../components/editor/useMaterialMeta'
import type { SourceRangeDialogProps } from '../components/editor/SourceRangeDialog'
import { useSubtitleDraft } from '../components/editor/useSubtitleDraft'
import { useFlushThen, useTimelineWrites } from '../components/editor/subtitleAutosave'
import { describeError } from '../lib/errors'
import { isDigitalHumanTimeline } from '../lib/digitalTimeline'
import { loadPlan, savePlan, type StoredPlan } from '../lib/storage'
import { toast } from '../lib/toast'
import { useEditorOutput } from './useEditorOutput'
import { useMediaVersionInfo } from './useMediaVersions'
import { usePlanActions } from './usePlanActions'
import { useProject } from './useProject'

export function useEditor(projectId: string) {
  const { project, loading, error: loadError, reload: reloadProject, setProject } = useProject(projectId)
  const writes = useTimelineWrites()
  writes.sync(project)
  const storedPlan = useMemo(() => loadPlan(projectId), [projectId])
  const [plan, setPlan] = useState<StoredPlan | null>(storedPlan)
  /** 方案"有/确定没有"都算定下来了；定下来之前不要急着自动生成空镜。 */
  const [planLoaded, setPlanLoaded] = useState(Boolean(storedPlan))
  /** 首次 apply-plan 走完了（成功、失败、或压根不需要）：之后右栏/时间轴照常挂出来。 */
  const [initialApplyDone, setInitialApplyDone] = useState(false)
  const timeline = project?.timeline ?? null
  const fps = fpsOf(timeline, plan?.plan ?? null)
  const totalFrames = durationFramesOf(timeline, plan?.plan ?? null)
  const [activeTab, setActiveTab] = useState<EditorTab>(() => (storedPlan ? 'library' : 'subtitles'))
  const [selectedIndex, setSelectedIndex] = useState(0)
  /** 点中的那条字幕：字幕动画按"这一条"绑，不按全片。 */
  const [selectedSubtitleId, setSelectedSubtitleId] = useState<string | null>(null)
  /** 时间轴框选到的字幕行（按字幕顺序）：给右栏做多选展示/批量改样式，单选时清空。 */
  const [marqueeSubtitleIds, setMarqueeSubtitleIds] = useState<string[]>([])
  const [playheadSec, setPlayheadSec] = useState(0)
  const [seekFrame, setSeekFrame] = useState<number | null>(null)
  const [picker, setPicker] = useState<{
    category: string
    keyword: string
    /** 打开大选择器时锁定的段号：选完素材必须回写这一段，不能跟着播放头漂。 */
    index: number
  } | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [banner, setBanner] = useState('')
  const [busy, setBusy] = useState<BusyKind>('')
  const busyRef = useRef(false)
  const initializedRef = useRef(false)
  // BGM/音效轨的状态：全在 timeline.audio_tracks 里，保存和字幕共用同一条写队列。
  const audio = useAudioTracks({
    project, setProject, writes, fps,
    fpsText: project?.timeline.fps ?? String(fps),
    durationFrames: totalFrames,
    playheadFrame: Math.round(playheadSec * fps),
    activeTab,
  })

  const fail = useCallback((exc: unknown) => {
    const message = describeError(exc)
    const text = exc instanceof ApiError && exc.status === 409
      ? `${message} · 时间轴被别处改过，请点「重新加载」再试`
      : message
    setBanner(text)
    toast('error', text)
  }, [])

  const subtitles = useSubtitleDraft({
    projectId, project, fps, totalFrames, activeTab, busy, busyRef, setBusy, setProject, setBanner, fail,
    writes,
  })
  const changeTab = useCallback((tab: EditorTab) => {
    if (tab !== 'subtitles') void subtitles.flush()
    setActiveTab(tab)
  }, [subtitles.flush])
  // 选中的字幕被删/被撤销掉后，选中态跟着消失，动画面板不会指向一条不存在的行。
  useEffect(() => {
    if (selectedSubtitleId
      && !subtitles.draftLines.some((line) => line.id === selectedSubtitleId)) {
      setSelectedSubtitleId(null)
    }
  }, [selectedSubtitleId, subtitles.draftLines])
  // 框选的行被删/被重排后，多选里只留还存在的 id（否则面板会挂着一批看不见的行）。
  useEffect(() => {
    if (marqueeSubtitleIds.length === 0) return
    const alive = new Set(subtitles.draftLines.map((line) => line.id))
    const next = marqueeSubtitleIds.filter((id) => alive.has(id))
    if (next.length !== marqueeSubtitleIds.length) setMarqueeSubtitleIds(next)
  }, [marqueeSubtitleIds, subtitles.draftLines])
  /** 单选一行时清掉框选多选：两者是互斥的两种选择方式。 */
  const selectSubtitleLine = useCallback((lineId: string | null) => {
    setSelectedSubtitleId(lineId)
    setMarqueeSubtitleIds([])
  }, [])
  // 有源片（或至少有时长）就能手动编辑：没分析方案也能自己加空镜区间。
  const hasSource = Boolean(sourceAssetOf(timeline) || (timeline?.duration_frames ?? 0) > 0)
  const mode: EditorMode = plan
    ? 'plan'
    : hasTimelineContent(project) || hasSource ? 'timeline' : 'empty'
  const apply = useEditorApply({ projectId, plan, project, busyRef, setBusy, setProject, setBanner, fail })
  const intervalEditor = useIntervalEditor({
    projectId, project, plan: plan?.plan ?? null, writes, saveSubtitlesNow: subtitles.saveNow,
    busyRef, setProject, setBanner, fail, onSelect: setSelectedIndex,
    subtitleTab: activeTab === 'subtitles',
    projectFps: fps,
  })
  // 素材自己的 fps/总帧数（重选时段、预览换算用）：按区间里出现的 asset 批量拉一次。
  const intervalAssetIds = useMemo(
    () => intervalEditor.intervals.map((interval) => interval.assetId).filter(Boolean),
    [intervalEditor.intervals],
  )
  const { meta: materialMeta, ensure: ensureMaterialMeta } = useMaterialMeta(intervalAssetIds)
  useEffect(() => {
    intervalEditor.applyMaterialMeta(materialMeta)
  }, [intervalEditor.applyMaterialMeta, materialMeta])
  /** 非空 = 「重选时段」弹窗正开着（只持局部草稿，确认才写回）。 */
  const [rangeEditIndex, setRangeEditIndex] = useState<number | null>(null)

  const sourceAsset = useMemo(() => sourceAssetOf(timeline), [timeline])
  // 首次进页要等 apply-plan 写完时间轴（冷缓存量样式约 10~15 秒）：这段时间先不查
  // 素材内容版本，免得扫描/哈希和 apply 抢后端；apply 结束（成功/失败/不需要）再查。
  const initialApplyPending = Boolean(
    plan && project && !initialApplyDone && !hasTimelineContent(project) && !banner,
  )
  const queuedApply = busy === 'generate' || initialApplyPending
  const mediaVersions = useMediaVersionInfo(queuedApply ? [] : [
    sourceAsset,
    ...intervalEditor.intervals.map((interval) => interval.assetId),
  ])
  const segments = useMemo<SegmentView[]>(
    () => buildIntervalSegments(
      intervalEditor.intervals, plan?.plan ?? null, timeline, subtitles.draftLines, fps,
      mediaVersions.versions, mediaVersions.readyFor,
    ),
    [fps, intervalEditor.intervals, mediaVersions, plan, subtitles.draftLines, timeline],
  )
  const blocks = useMemo<StripBlock[]>(() => buildStripBlocks(segments), [segments])
  // 「重选时段」弹窗数据：只对非保留、有素材、meta 已到的段开放；弹窗只持局部草稿。
  const rangeEditor = useMemo<Omit<SourceRangeDialogProps, 'onConfirm' | 'onCancel'> | null>(() => {
    if (rangeEditIndex === null) return null
    const segment = segments[rangeEditIndex]
    if (!segment || segment.kept || !segment.assetId) return null
    const meta = materialMeta[segment.assetId]
    if (!meta || !(meta.fps > 0) || !(meta.frames > 0)) return null
    return {
      segmentIndex: segment.index,
      filename: meta.filename,
      assetId: segment.assetId,
      contentHash: meta.contentHash,
      width: meta.width,
      height: meta.height,
      srcFps: meta.fps,
      srcFrames: meta.frames,
      projectFps: fps,
      intervalFrames: segment.endFrame - segment.startFrame,
      currentSrcIn: segment.srcInFrame,
    }
  }, [fps, materialMeta, rangeEditIndex, segments])
  const openReselectRange = useCallback((index: number) => {
    const segment = segments[index]
    if (!segment || segment.kept || !segment.assetId || busyRef.current) return
    const meta = materialMeta[segment.assetId]
    if (meta && meta.fps > 0 && meta.frames > 0) {
      setRangeEditIndex(index)
      return
    }
    void ensureMaterialMeta(segment.assetId).then((fresh) => {
      if (fresh && fresh.fps > 0 && fresh.frames > 0) setRangeEditIndex(index)
      else toast('error', '素材信息还没加载出来，稍后再试')
    })
  }, [busyRef, ensureMaterialMeta, materialMeta, segments])
  const closeReselectRange = useCallback(() => setRangeEditIndex(null), [])
  const applyReselectRange = useCallback((srcInFrame: number) => {
    if (rangeEditIndex === null) return
    intervalEditor.reselectSourceIn(rangeEditIndex, srcInFrame)
    setRangeEditIndex(null)
    toast('ok', '已替换片段时段')
  }, [intervalEditor.reselectSourceIn, rangeEditIndex])
  useEffect(() => {
    if (rangeEditIndex !== null && !segments[rangeEditIndex]) setRangeEditIndex(null)
  }, [rangeEditIndex, segments])
  // 空镜块右键「识别当前空镜段字幕」：只读识别 → 并进字幕草稿（替换块内旧行、可撤销）。
  const detect = useDetectSubtitles({
    projectId,
    segments,
    draftLines: subtitles.draftLines,
    sourceAsset,
    digital: isDigitalHumanTimeline(timeline),
    replaceRangeLines: subtitles.replaceRangeLines,
    onDetected: () => changeTab('subtitles'),
    fail,
  })
  const totalReplacedSec = useMemo(
    () => segments.reduce((sum, segment) => sum + (segment.kept ? 0 : segment.endSec - segment.startSec), 0),
    [segments],
  )
  const keptCount = intervalEditor.intervals.filter((interval) => interval.kept).length
  const loopWarningCount = segments.filter((segment) => segment.loopCount > 1 && !segment.kept).length
  const mergeEnabled = intervalEditor.intervals.map((_, index) =>
    canMergeNext(intervalEditor.intervals, index))
  /** 字幕是旧流程生成的（没有 style_source）：文字/样式可能对不上原片，提示一键重建。 */
  const staleSubtitles = Boolean(
    timeline
    && (timeline.subtitles.lines?.length ?? 0) > 0
    && !timeline.subtitles.style_source,
  )

  useEffect(() => {
    if (segments.length > 0 && selectedIndex >= segments.length) setSelectedIndex(0)
  }, [segments.length, selectedIndex])
  useEffect(() => {
    // 本地方案（localStorage）被清掉时，空镜轨会变只读。
    // 后端一直留着最近一份计划快照，这里拿它兜底（404 = 确实没分析过）。
    if (planLoaded) return
    let alive = true
    getProjectPlan(projectId)
      .then((body) => {
        if (!alive) return
        savePlan(projectId, { jobId: body.job_id, plan: body.plan })
        setPlan(loadPlan(projectId))
        setPlanLoaded(true)
      })
      .catch(() => {
        if (alive) setPlanLoaded(true)
      })
    return () => {
      alive = false
    }
  }, [planLoaded, projectId])
  useEffect(() => {
    if (!project || !planLoaded || initializedRef.current) return
    initializedRef.current = true
    // 0 段方案 apply 也生成不出区间：直接进编辑器手动加，别把面板一直锁在「生成中」。
    if (!plan || plan.plan.segments.length === 0 || hasTimelineContent(project)) {
      setInitialApplyDone(true)
      return
    }
    void writes.run(() => apply.generateInitial()).finally(() => setInitialApplyDone(true))
  }, [apply, plan, planLoaded, project, writes])

  const safeIndex = segments.length === 0 ? 0 : Math.min(selectedIndex, segments.length - 1)
  const selectedSegment = segments[safeIndex] ?? null
  const projectName = plan?.plan.project || project?.title || ''
  const outputActions = useEditorOutput({
    projectId, project, subtitlesDirty: subtitles.dirty, persistSubtitles: subtitles.persist,
    setProject, busyRef, setBusy, fail,
  })
  const requestExport = useFlushThen(subtitles.flush, outputActions.requestExport)

  const openPicker = useCallback((keyword: string, index?: number) => {
    if (mode === 'empty') return
    const targetIndex = index ?? safeIndex
    const target = segments[targetIndex]
    setSelectedIndex(targetIndex)
    setPicker({
      category: target?.category || target?.sourceCategory || '',
      keyword,
      index: targetIndex,
    })
  }, [mode, safeIndex, segments])
  const chooseMaterial = useCallback((material: MaterialItem, index?: number) => {
    intervalEditor.chooseMaterial(material, index ?? safeIndex)
  }, [intervalEditor, safeIndex])
  const chooseFromPicker = useCallback((material: MaterialItem) => {
    const targetIndex = picker?.index ?? safeIndex
    setPicker(null)
    intervalEditor.chooseMaterial(material, targetIndex)
  }, [intervalEditor, picker?.index, safeIndex])
  const selectSegment = useCallback((index: number) => {
    setSelectedIndex(index)
    if (mode !== 'empty') changeTab('library')
  }, [changeTab, mode])
  /** 右键新建区间后直接切到空镜库：下一步就是选素材。 */
  const addRange = useCallback((startFrame: number, endFrame: number) => {
    if (mode === 'empty') return
    intervalEditor.addRange(startFrame, endFrame)
    changeTab('library')
  }, [changeTab, intervalEditor.addRange, mode])
  const reportPlayhead = useCallback((sec: number) => {
    setPlayheadSec(Number.isFinite(sec) && sec > 0 ? sec : 0)
  }, [])
  const seekSourceFrame = useCallback((frame: number) => setSeekFrame(Math.max(0, Math.round(frame))), [])
  const splitAtPlayhead = useCallback((frame: number) => {
    const index = intervalEditor.intervals.findIndex(
      (row) => !row.kept && frame >= row.startFrame && frame < row.endFrame,
    )
    if (index < 0) {
      toast('info', '播放头不在任何空镜区间里，先拖到要拆的位置')
      return
    }
    intervalEditor.splitAt(index, frame)
  }, [intervalEditor])
  const reload = useCallback(() => {
    setBanner('')
    reloadProject()
  }, [reloadProject])
  const retrySave = useCallback(() => {
    if (intervalEditor.error) intervalEditor.retry()
    if (subtitles.error) void subtitles.flush()
  }, [intervalEditor.error, intervalEditor.retry, subtitles.error, subtitles.flush])
  const planActions = usePlanActions({
    projectId, plan, writes, saveSubtitles: subtitles.saveNow,
    busyRef, setBusy, setBanner, setProject, fail,
  })

  return {
    project, plan, projectName, loading, loadError, mode, initialApplyPending,
    audio,
    activeTab, setActiveTab: changeTab,
    segments, blocks, intervals: intervalEditor.intervals, mergeEnabled,
    selectedIndex: safeIndex, selectedSegment, sourceAsset, fps,
    /** 「识别当前空镜段字幕」的进行中/确认状态 + 入口。 */
    detectingIndex: detect.detectingIndex,
    detectConfirm: detect.confirm,
    requestDetectSubtitles: detect.requestDetect,
    confirmDetectSubtitles: detect.confirmDetect,
    cancelDetectSubtitles: detect.cancelDetect,
    /** 「重选时段」弹窗数据与入口（只改当前段素材入点，一次撤销）。 */
    rangeEditor, openReselectRange, closeReselectRange, applyReselectRange,
    totalSec: totalSecOf(timeline, plan?.plan ?? null), durationFrames: totalFrames,
    playheadSec, seekFrame, totalReplacedSec, keptCount, loopWarningCount,
    draftLines: subtitles.draftLines, style: subtitles.style,
    styleSource: timeline?.subtitles.style_source ?? null,
    styleEdited: subtitles.styleEdited,
    burnIn: subtitles.burnIn,
    dirty: subtitles.dirty, editedCount: subtitles.editedCount,
    /** 还没选素材、写不进后端的空镜区间数（顶栏据此标"未保存"）。 */
    unsavedIntervalCount: intervalEditor.pendingCount,
    busy,
    saving: intervalEditor.saving || subtitles.saving,
    saveError: intervalEditor.error || subtitles.error,
    retrySave,
    staleSubtitles,
    applyingPlan: busy === 'apply',
    applyLatestPlan: planActions.applyLatestPlan,
    rebuilding: planActions.rebuilding,
    rebuildSubtitles: planActions.rebuildSubtitles,
    banner,
    output: outputActions.output, existingOutput: outputActions.existing,
    picker, historyOpen,
    openHistory: () => setHistoryOpen(true), closeHistory: () => setHistoryOpen(false),
    canUndo: intervalEditor.canUndo, canRedo: intervalEditor.canRedo,
    undo: intervalEditor.undo, redo: intervalEditor.redo,
    beginBoundaryDrag: intervalEditor.beginBoundaryDrag,
    previewBoundary: intervalEditor.previewBoundaryAt,
    commitBoundary: intervalEditor.commitBoundary,
    beginMove: intervalEditor.beginMove,
    previewMove: intervalEditor.previewMove,
    commitMove: intervalEditor.commitMove,
    nudgeInterval: intervalEditor.nudgeInterval,
    addRange, splitAt: intervalEditor.splitAt,
    splitAtPlayhead, mergeNext: intervalEditor.mergeNext,
    deleteInterval: intervalEditor.deleteInterval,
    keepInterval: intervalEditor.keep, unkeepInterval: intervalEditor.unkeep,
    restoreIntervalAi: intervalEditor.restoreOne, restoreAllAi: intervalEditor.restoreAll,
    chooseMaterial, selectSegment, focusSegment: setSelectedIndex,
    reportPlayhead, seekSourceFrame, clearSeekFrame: () => setSeekFrame(null),
    splitSubtitleAtCursor: subtitles.splitAtCursor,
    mergeSubtitlePrev: subtitles.mergePrev,
    deleteSubtitleLine: subtitles.deleteLine,
    deleteSubtitleLines: subtitles.deleteLines,
    addSubtitleLine: subtitles.addLine,
    moveSubtitleLine: subtitles.moveLine, resizeSubtitleLine: subtitles.resizeLine,
    addSubtitleLineRange: subtitles.addLineRange,
    openPicker, closePicker: () => setPicker(null), chooseFromPicker,
    changeSubtitleText: subtitles.changeText,
    nudgeSubtitleStart: subtitles.nudgeStart,
    updateSubtitleStyle: subtitles.updateStyle, resetSubtitleStyle: subtitles.resetStyle,
    updateSubtitleLineAnimation: subtitles.updateLineAnimation,
    clearSubtitleLineAnimation: subtitles.clearLineAnimation,
    updateSubtitleLineHuazi: subtitles.updateLineHuazi,
    clearSubtitleLineHuazi: subtitles.clearLineHuazi,
    updateSubtitleLineHighlights: subtitles.updateLineHighlights,
    updateSubtitleLineStyle: subtitles.updateLineStyle,
    selectedSubtitleId,
    selectSubtitleLine,
    /** 时间轴框选的字幕行（按字幕顺序）；右栏多选/批量样式用它。 */
    selectedLineIds: marqueeSubtitleIds,
    setSelectedLineIds: setMarqueeSubtitleIds,
    toggleBurnIn: subtitles.toggleBurnIn, saveSubtitles: subtitles.save,
    undoSubtitle: subtitles.undo, redoSubtitle: subtitles.redo,
    canUndoSubtitle: subtitles.canUndo, canRedoSubtitle: subtitles.canRedo,
    importSubtitlesSrt: subtitles.importSrt, exportSubtitlesSrt: subtitles.exportSrt,
    requestExport, closeOutput: outputActions.closeOutput,
    reload, dismissBanner: () => setBanner(''),
    /** 剪辑等窄接口自己写回后拿新工程：和保存链路一样替换整份工程状态。 */
    applyProject: setProject,
  }
}
export type EditorController = ReturnType<typeof useEditor>
