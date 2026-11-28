/**
 * 时间轴主装配：工具条 + 六轨（轨道区在 TimelineLanes 里）+ 菜单。
 * 轨道内容按帧占百分比；缩放只改 canvasWidth，所有轨道共用同一个滚动容器。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { SubtitleLine } from '../../api/types'
import type { Clip } from '../../api/typesClips'
import { formatFrameTimecode } from '../../lib/frameTimecode'
import { toast } from '../../lib/toast'
import {
  blockAtFrame, buildSubtitleBlocks, percentOfFrame, snapTargetsOf,
  type StripBlock,
} from './stripModel'
import type { TimelineMenuItem, TimelineMenuState } from './TimelineContextMenu'
import { TimelineContextMenu } from './TimelineContextMenu'
import { brollMenuItems, sourceMenuItems } from './timelineMenus'
import { ClipShiftBar } from './ClipShiftBar'
import { TimelineHead } from './TimelineHead'
import { TimelineLanes } from './TimelineLanes'
import { timelineHeights, useDockHeight } from './timelineStyle'
import type { ClipMap } from './useFilmPlayback'
import type { ClipShiftPrompt } from './useClipEdit'
import { useTimelineDeleteKey } from './useTimelineDeleteKey'
import { MIN_INTERVAL_FRAMES } from './intervalModel'
import { MIN_LINE_FRAMES } from './subtitleModel'
import { useTimelineDrag } from './useTimelineDrag'
import { useTimelineMarquee } from './useTimelineMarquee'
import { useTimelineShortcuts } from './useTimelineShortcuts'
import { useTimelineViewportV2 } from './timelineViewport'
import '../../styles/timeline.css'

export interface TimelineStripProps {
  blocks: StripBlock[]
  subtitles: SubtitleLine[]
  fps: number
  durationFrames: number
  sourceAsset: string
  canvasAspect: number
  selectedIndex: number
  playheadFrame: number
  playing: boolean
  canOperate: boolean
  canSplit: boolean
  previewEnabled: boolean
  previewFrame: number | null
  snapEnabled: boolean
  /** 空镜块右键「识别当前空镜段字幕」：有源片、非数字人、可编辑才让点。 */
  canDetectSubtitles: boolean
  /** 正在识别的那一段（null = 没在识别）。 */
  detectingIndex: number | null
  onDetectSubtitles: (index: number) => void
  /** 空镜块右键「重选时段…」：保存中禁用；只改素材入点。 */
  canReselectRange: boolean
  onReselectRange: (index: number) => void
  onSeekFrame: (frame: number) => void
  onPreviewFrame: (frame: number | null) => void
  onTogglePlay: () => void
  onSelect: (index: number) => void
  onSplit: (frame?: number) => void
  onBoundaryStart: () => void
  onBoundaryPreview: (index: number, side: 'start' | 'end', frame: number) => void
  onBoundaryCommit: () => void
  onMoveStart: (index: number) => void
  onMovePreview: (index: number, deltaFrames: number) => void
  onMoveCommit: () => void
  onAddRange: (startFrame: number, endFrame: number) => void
  onSeekLine: (frame: number) => void
  selectedLineId?: string | null
  onSelectLine?: (lineId: string) => void
  onClearLineSelection?: () => void
  /** 框选到的字幕行（按字幕顺序）：右栏多选/批量样式的来源。 */
  onMarqueeLines?: (lineIds: string[]) => void
  onMoveLine: (lineId: string, deltaFrames: number) => void
  onAddLineRange: (startFrame: number, endFrame: number) => void
  onResizeLine: (lineId: string, edge: 'start' | 'end', frame: number) => void
  onDeleteLine: (lineId: string) => void
  /** 框选批量删字幕：一次传全部行号（一条条删会读到旧草稿）。 */
  onDeleteLines: (lineIds: string[]) => void
  onDeleteInterval: (index: number) => void
  onNudgeInterval: (index: number, deltaFrames: number) => void
  onChooseMaterial: (index: number) => void
  onKeep: (index: number) => void
  onUnkeep: (index: number) => void
  onRestore: (index: number) => void
  onMerge: (index: number) => void
  onSplitSegment: (index: number, frame: number) => void
  onTogglePreview: () => void
  onToggleSnap: () => void
  canUndo: boolean
  canRedo: boolean
  onUndo: () => void
  onRedo: () => void
  /** 成片片段表（老工程是一条补全的连续片段）。 */
  clips: Clip[]
  clipMap: ClipMap | null
  /** 剪掉播放头左边/右边的原片（走 /clips，成片变短）。 */
  onTrimSource: (side: 'head' | 'tail', frame: number) => void
  /** 删掉框选的原片时间范围（走 /clips，成片变短）。 */
  onDeleteSourceRange: (startFrame: number, endFrame: number) => void
  clipSaving: boolean
  shiftPrompt: ClipShiftPrompt | null
  onShiftSubtitles: () => void
  onDismissShift: () => void
}

/** 吸附按屏幕像素算，换算成帧数；缩放后手感一致。 */
const SNAP_PX = 8
/** 空白处右键新建默认多长：2 秒（按工程帧率换算成帧）。 */
const NEW_RANGE_SEC = 2

export function TimelineStrip(props: TimelineStripProps) {
  const {
    blocks, subtitles, fps, durationFrames, sourceAsset, canvasAspect, selectedIndex,
    playheadFrame, playing, canOperate, canSplit, previewEnabled, previewFrame, snapEnabled,
    onSeekFrame, onPreviewFrame, onTogglePlay, onSelect, onSplit,
  } = props
  const view = useTimelineViewportV2(durationFrames, playheadFrame, playing, fps)
  const cardRef = useRef<HTMLDivElement>(null)
  const dockHeight = useDockHeight(cardRef)

  // React 的 onWheel 是 passive 的，preventDefault 拦不住浏览器 Ctrl+滚轮缩放；
  // 这里挂原生非 passive 监听，让 Ctrl/⌘+滚轮只缩放时间轴、不动页面。
  useEffect(() => {
    const node = view.scrollRef.current
    if (!node) return
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) return
      event.preventDefault()
      view.zoomAtClientX(event.clientX, event.deltaY < 0 ? 1.15 : 1 / 1.15)
    }
    node.addEventListener('wheel', onWheel, { passive: false })
    return () => node.removeEventListener('wheel', onWheel)
  }, [view.scrollRef, view.zoomAtClientX])
  const [localLineId, setLocalLineId] = useState<string | null>(null)
  const selectedLineId = props.selectedLineId !== undefined
    ? props.selectedLineId
    : localLineId
  const [segmentArmed, setSegmentArmed] = useState(false)
  const [playheadSnap, setPlayheadSnap] = useState<number | null>(null)
  const [menu, setMenu] = useState<TimelineMenuState | null>(null)
  const hoverRaf = useRef<number | null>(null)
  const hoverLast = useRef<number | null>(null)

  const clearLine = useCallback(() => {
    setLocalLineId(null)
    props.onClearLineSelection?.()
  }, [props.onClearLineSelection])
  const clearSegment = useCallback(() => setSegmentArmed(false), [])

  useEffect(() => {
    if (selectedLineId && !subtitles.some((line) => line.id === selectedLineId)) {
      setLocalLineId(null)
      props.onClearLineSelection?.()
    }
  }, [props.onClearLineSelection, selectedLineId, subtitles])

  const subtitleBlocks = useMemo(() => buildSubtitleBlocks(subtitles, fps), [subtitles, fps])
  const snapTargets = useMemo(
    () => snapTargetsOf(blocks, subtitleBlocks),
    [blocks, subtitleBlocks],
  )
  // 按屏幕像素换算帧数；最少 1 帧。最大缩放下 1 帧约 8px，取整后可能算出 <1，
  // 会出现"怎么都吸不上"，所以下限卡 1 帧。
  const snapThresholdFrames = view.pxPerFrame > 0
    ? Math.max(1, SNAP_PX / view.pxPerFrame)
    : 1
  const activeTargets = snapEnabled ? snapTargets : []
  const activeIndex = blockAtFrame(blocks, playheadFrame)?.segmentIndex ?? -1

  const clearMarqueeRef = useRef<() => void>(() => {})
  const selectSegment = (index: number) => {
    clearMarqueeRef.current()
    setSegmentArmed(true)
    setLocalLineId(null)
    props.onClearLineSelection?.()
    onSelect(index)
  }
  const selectLine = (lineId: string) => {
    clearMarqueeRef.current()
    setLocalLineId(lineId)
    props.onSelectLine?.(lineId)
    setSegmentArmed(false)
  }
  const clearSelection = () => {
    clearMarqueeRef.current()
    setLocalLineId(null)
    props.onClearLineSelection?.()
    setSegmentArmed(false)
  }

  const clearPreview = useCallback(() => {
    hoverLast.current = null
    if (hoverRaf.current !== null) {
      cancelAnimationFrame(hoverRaf.current)
      hoverRaf.current = null
    }
    onPreviewFrame(null)
  }, [onPreviewFrame])

  const schedulePreview = (frame: number) => {
    if (!previewEnabled || playing) return
    if (hoverLast.current === frame) return
    hoverLast.current = frame
    if (hoverRaf.current !== null) cancelAnimationFrame(hoverRaf.current)
    hoverRaf.current = requestAnimationFrame(() => {
      hoverRaf.current = null
      onPreviewFrame(frame)
    })
  }

  const handleSeekFrame = useCallback((frame: number) => {
    clearPreview()
    onSeekFrame(frame)
  }, [clearPreview, onSeekFrame])

  const openMenu = (event: { clientX: number; clientY: number }, index: number) => {
    const block = blocks[index]
    if (!block) return
    selectSegment(index)
    const items = brollMenuItems({
      index,
      kept: block.kept,
      hasAsset: Boolean(block.assetId),
      canDetect: props.canDetectSubtitles,
      canReselect: props.canReselectRange,
      detecting: props.detectingIndex === index,
      playheadFrame,
      onChooseMaterial: props.onChooseMaterial,
      onKeep: props.onKeep,
      onUnkeep: props.onUnkeep,
      onRestore: props.onRestore,
      onSplitAtPlayhead: props.onSplitSegment,
      onMerge: props.onMerge,
      onDelete: props.onDeleteInterval,
      onDetectSubtitles: props.onDetectSubtitles,
      onReselectRange: props.onReselectRange,
    })
    setMenu({ x: event.clientX, y: event.clientY, items })
  }

  const drag = useTimelineDrag({
    blocks,
    durationFrames,
    frameAtClientX: view.frameAtClientX,
    canOperate,
    selectedIndex,
    snapTargets: activeTargets,
    snapThresholdFrames,
    onSeekFrame: handleSeekFrame,
    // 点空镜块只选中，播放头留在原地（用户 2026-11-22）：以前会跳到块首，想拉前边界就变成拖播放头。
    onPickSegment: (index) => selectSegment(index),
    onBoundaryStart: props.onBoundaryStart,
    onBoundaryPreview: props.onBoundaryPreview,
    onBoundaryCommit: props.onBoundaryCommit,
    onMoveStart: props.onMoveStart,
    onMovePreview: props.onMovePreview,
    onMoveCommit: props.onMoveCommit,
    onAddRange: props.onAddRange,
    onOpenMenu: openMenu,
    onChooseMaterial: props.onChooseMaterial,
  })

  const marquee = useTimelineMarquee({
    blocks,
    subtitles,
    trackRef: drag.trackRef,
    frameAtClientX: view.frameAtClientX,
    enabled: canOperate,
    onStart: () => { setSegmentArmed(false); clearLine() },
    // 轨道内空白点击也不 seek 播放头（用户 2026-11-22）；框选松手还是会清掉多选。
    onTapFrame: () => {},
    onDeleteLines: props.onDeleteLines,
    onDeleteIntervals: (indexes) => indexes.forEach(props.onDeleteInterval),
    onMoveLine: props.onMoveLine,
    onNudgeInterval: props.onNudgeInterval,
  })
  const marqueeSelection = marquee.selection
  const onMarqueeLines = props.onMarqueeLines
  // 框选到的字幕行交给右栏（按字幕顺序）；清空时发空数组。前面的选择函数要清框选，存一份 ref 备用。
  clearMarqueeRef.current = marquee.clear
  useEffect(() => { onMarqueeLines?.(marqueeSelection?.lines ?? []) },
    [marqueeSelection, onMarqueeLines])
  const deleteRange = (startFrame: number, endFrame: number) => {
    marquee.clear(); clearSelection()
    props.onDeleteSourceRange(startFrame, endFrame)
  }
  useTimelineDeleteKey(
    { selectedLineId, segmentArmed, canOperate, selectedIndex, marquee: marqueeSelection },
    {
      onDeleteLine: props.onDeleteLine,
      onDeleteInterval: props.onDeleteInterval,
      clearLine,
      clearSegment,
      // 框选优先：框里有什么删什么（不动 clips）；只框原片轨才走删段
      onDeleteMarquee: () => { marquee.deleteSelection(); clearSelection() },
      onDeleteRange: deleteRange,
    },
  )
  const openSourceMenu = (event: React.MouseEvent<HTMLDivElement>): boolean => {
    const lane = (event.target as HTMLElement).closest('[data-lane]')?.getAttribute('data-lane')
    if (lane !== 'source') return false
    event.preventDefault()
    const items = sourceMenuItems({
      playheadFrame,
      range: marquee.selection?.range ?? null,
      onTrimSource: props.onTrimSource,
      onDeleteRange: deleteRange,
    })
    setMenu({ x: event.clientX, y: event.clientY, items })
    return true
  }
  /** 空白处右键新建的默认区间：点击帧起 2 秒，不越过片尾。 */
  /** 同轨下一个块的起点（没有就片尾）：从点击帧往后还能用多长。 */
  const spaceAfter = (ranges: Array<[number, number]>, frame: number): number => {
    let end = durationFrames
    for (const [start] of ranges) {
      if (start > frame && start < end) end = start
    }
    return Math.max(0, end - frame)
  }
  /** 空镜轨/字幕轨空白处右键：弹菜单（新建字幕 / 新建空镜区间），点到哪就建在哪。 */
  const openCreateMenu = (event: React.MouseEvent<HTMLDivElement>): boolean => {
    const target = event.target as HTMLElement
    const lane = target.closest('[data-lane]')?.getAttribute('data-lane') ?? ''
    if (lane !== 'broll' && lane !== 'subtitle') return false
    if (target.closest('[data-seg],[data-line-id]')) return false
    event.preventDefault()
    const frame = view.frameAtClientX(event.clientX)
    // 片尾之后是空白时间轴：两个新建项都禁用（不出片外区间）
    const inFilm = frame < durationFrames
    const brollSpace = inFilm
      ? spaceAfter(blocks.map((block) => [block.startFrame, block.endFrame]), frame) : 0
    const subSpace = inFilm
      ? spaceAfter(subtitles.map((line) => [line.start_frame, line.end_frame]), frame) : 0
    // 缝隙短就按可用空间缩短；再短到现有编辑下限（空镜 8 帧 / 字幕 6 帧）就禁用
    const brollLength = Math.min(Math.round(fps * NEW_RANGE_SEC), brollSpace)
    const subLength = Math.min(Math.round(fps * NEW_RANGE_SEC), subSpace)
    const create = (length: number, add: (start: number, end: number) => void) => () => {
      if (length < 1) { toast('info', '这里没有空位了'); return }
      add(frame, frame + length)
      handleSeekFrame(frame)
    }
    const items: TimelineMenuItem[] = [
      { label: '新建字幕', disabled: subLength < MIN_LINE_FRAMES,
        onSelect: create(subLength, props.onAddLineRange) },
      { label: '新建空镜区间',
        disabled: !canOperate || brollLength < MIN_INTERVAL_FRAMES,
        onSelect: create(brollLength, props.onAddRange) },
    ]
    setMenu({ x: event.clientX, y: event.clientY, items })
    return true
  }
  const handleContextMenu = (event: React.MouseEvent<HTMLDivElement>) => {
    if (openSourceMenu(event)) return
    if (openCreateMenu(event)) return
    drag.onContextMenu(event)
  }
  const splitNow = () => onSplit(previewFrame !== null ? previewFrame : playheadFrame)

  const stepSegment = (direction: -1 | 1) => {
    if (blocks.length === 0) return
    const current = blocks.findIndex((block) => block.segmentIndex === selectedIndex)
    const base = current >= 0 ? current : 0
    const next = Math.min(Math.max(base + direction, 0), blocks.length - 1)
    selectSegment(blocks[next].segmentIndex)
    handleSeekFrame(blocks[next].startFrame)
  }

  useTimelineShortcuts({
    fps, durationFrames, currentFrame: playheadFrame, selectedIndex,
    segmentCount: blocks.length,
    onTogglePlay, onSeekFrame: handleSeekFrame, onStepSegment: stepSegment,
    onNudgeSelected: (delta) => props.onNudgeInterval(selectedIndex, delta),
    onSplit: splitNow, onZoomIn: view.zoomIn, onZoomOut: view.zoomOut, onFit: view.fit,
    onToggleSnap: props.onToggleSnap, onTogglePreview: props.onTogglePreview,
    onEscape: () => { setMenu(null); clearPreview(); marquee.clear() },
  })

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    drag.onPointerMove(event)
    if (event.buttons === 0) schedulePreview(view.frameAtClientX(event.clientX))
  }

  const previewLeft = previewFrame !== null && view.renderFrames > 0
    ? percentOfFrame(previewFrame, view.renderFrames)
    : 0
  const zoomTo = (next: number) => {
    const node = view.scrollRef.current
    if (!node) return
    const rect = node.getBoundingClientRect()
    view.zoomAtClientX(rect.left + rect.width / 2, next / view.zoom)
  }

  return (
    <div ref={cardRef} className="ed-card ed-tl-card" style={timelineHeights(dockHeight)}>
      <ClipShiftBar
        prompt={props.shiftPrompt}
        saving={props.clipSaving}
        onShift={props.onShiftSubtitles}
        onDismiss={props.onDismissShift}
      />
      <TimelineHead
        zoom={view.zoom}
        minZoom={view.minZoom}
        maxZoom={view.maxZoom}
        canOperate={canOperate}
        canSplit={canSplit}
        previewEnabled={previewEnabled}
        snapEnabled={snapEnabled}
        canUndo={props.canUndo}
        canRedo={props.canRedo}
        onZoomTo={zoomTo}
        onFit={view.fit}
        onTogglePreview={props.onTogglePreview}
        onToggleSnap={props.onToggleSnap}
        onSplit={splitNow}
        onUndo={props.onUndo}
        onRedo={props.onRedo}
      />
      <TimelineLanes
        view={view}
        blocks={blocks}
        subtitleBlocks={subtitleBlocks}
        sourceAsset={sourceAsset}
        canvasAspect={canvasAspect}
        fps={fps}
        durationFrames={durationFrames}
        renderFrames={view.renderFrames}
        filmWidth={view.filmWidth}
        playheadFrame={playheadFrame}
        selectedIndex={selectedIndex}
        activeIndex={activeIndex}
        selectedLineId={selectedLineId}
        canOperate={canOperate}
        previewEnabled={previewEnabled}
        previewFrame={previewFrame}
        activeTargets={activeTargets}
        snapThresholdFrames={snapThresholdFrames}
        shownSnap={drag.snapFrame ?? playheadSnap}
        drag={drag}
        marquee={marquee}
        marqueeSelection={marqueeSelection}
        clips={props.clips}
        clipMap={props.clipMap}
        onPointerMove={onPointerMove}
        onContextMenu={handleContextMenu}
        onClearPreview={clearPreview}
        onSeekFrame={handleSeekFrame}
        onPlayheadSnap={setPlayheadSnap}
        onSelectLine={selectLine}
        onActivateLine={props.onSeekLine}
        onClearSelection={clearSelection}
        onMoveLine={props.onMoveLine}
        onAddLineRange={props.onAddLineRange}
        onResizeLine={props.onResizeLine}
      />
      {previewEnabled && previewFrame !== null && (
        <span className="ed-preview-time" style={{ left: `${previewLeft}%` }}>
          {formatFrameTimecode(previewFrame, fps)}
        </span>
      )}
      <TimelineContextMenu menu={menu} onClose={() => setMenu(null)} />
    </div>
  )
}
