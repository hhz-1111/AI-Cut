/**
 * 时间轴框选：在轨道空白处按下拖出虚线框，框住哪几块就选中哪几块
 * （空镜区间 + 字幕行）。这里只算几何和命中，不改时间轴数据；
 * 批量删、批量移交给调用方接 editor 的动作。
 *
 * 两条边界写死：
 *   · 按下点必须是空白（不是某块、不是拖边手柄、不是播放头），否则这次按下不归框选；
 *   · 拖过 4px 才算框选，纯点击交给 onTapFrame 去定位播放头。
 */

import { useRef, useState, type PointerEvent, type RefObject } from 'react'
import type { SubtitleLine } from '../../api/types'
import type { StripBlock } from './stripModel'

/** 和 useTimelineDrag 一个阈值：拖过这么多像素才算真在拖。 */
const DRAG_THRESHOLD_PX = 4

/** 落在这些元素上的按下不算空白：块、拖边手柄、播放头。 */
const ITEM_SELECTOR = '[data-seg],[data-line-id],[data-sub-handle],[data-handle],'
  + '[data-playhead-grip]'

/** 只有这三条轨能起框选；标尺是拖播放头，BGM/音效轨有自己的一套手势。 */
const MARQUEE_LANES = ['broll', 'subtitle', 'source']

export interface MarqueeSelection {
  /** 命中的空镜区间 segmentIndex（升序）。 */
  segments: number[]
  /** 命中的字幕行 id（按字幕顺序）。 */
  lines: string[]
  /** 只框了原片轨时的时间范围（成片帧，半开）；有块命中就不设它。 */
  range?: { startFrame: number; endFrame: number } | null
}

/** 时间轴局部坐标（相对轨道左上角），调用方直接拿去绝对定位画框。 */
export interface MarqueeRect {
  left: number
  top: number
  width: number
  height: number
}

export interface MarqueeHitArgs {
  blocks: StripBlock[]
  lines: SubtitleLine[]
  /** 框覆盖的成片帧范围，半开 [startFrame, endFrame)。 */
  startFrame: number
  endFrame: number
  /** 框在垂直方向盖住了哪几条轨（data-lane 的值，如 broll/subtitle）。 */
  lanes: string[]
}

function overlaps(startFrame: number, endFrame: number, begin: number, end: number): boolean {
  return begin < endFrame && end > startFrame
}

/** 框内命中：只认空镜轨上的区间和字幕轨上的行，别的轨不参与多选。 */
export function hitTestMarquee(args: MarqueeHitArgs): MarqueeSelection {
  const { blocks, lines, startFrame, endFrame, lanes } = args
  // 零宽框（只上下拖）没有面积，不该把那一帧下面所有块都选中
  if (endFrame <= startFrame) return { segments: [], lines: [] }
  const segments = lanes.includes('broll')
    ? blocks
      .filter((block) => overlaps(startFrame, endFrame, block.startFrame, block.endFrame))
      .map((block) => block.segmentIndex)
    : []
  const lineIds = lanes.includes('subtitle')
    ? lines
      .filter((line) => overlaps(startFrame, endFrame, line.start_frame, line.end_frame))
      .map((line) => line.id)
    : []
  return { segments, lines: lineIds }
}

/** 框在垂直方向盖住了哪几条轨；标尺不参与（在标尺上拖是拖播放头）。 */
function laneKeysBetween(track: HTMLElement, top: number, bottom: number): string[] {
  const nodes = Array.from(track.querySelectorAll<HTMLElement>('[data-lane]'))
  return nodes
    .filter((node) => {
      const rect = node.getBoundingClientRect()
      return rect.bottom > top && rect.top < bottom
    })
    .map((node) => node.dataset.lane ?? '')
    .filter((key) => key !== '' && key !== 'ruler')
}

/** 拖出来的框，换成轨道局部坐标（相对轨道左上角），调用方直接绝对定位。 */
function localRect(track: HTMLElement, startX: number, startY: number,
                   clientX: number, clientY: number): MarqueeRect {
  const trackRect = track.getBoundingClientRect()
  const left = Math.min(startX, clientX) - trackRect.left
  const top = Math.min(startY, clientY) - trackRect.top
  return { left, top, width: Math.abs(clientX - startX), height: Math.abs(clientY - startY) }
}

interface DragState {
  pointerId: number
  startX: number
  startY: number
  /** 按下点对应的成片帧，纯点击时用来定位播放头。 */
  originFrame: number
  dragging: boolean
}

export interface TimelineMarqueeArgs {
  blocks: StripBlock[]
  subtitles: SubtitleLine[]
  /** 时间轴轨道根元素，和 useTimelineDrag 的 trackRef 是同一个。 */
  trackRef: RefObject<HTMLDivElement | null>
  /** 鼠标 x → 成片帧，由时间轴视口给。 */
  frameAtClientX: (clientX: number) => number
  /** 不能编辑时（成片预览）不接框选。 */
  enabled: boolean
  /** 真开始框了（拖过阈值）通知调用方：清掉单块/单行选择。 */
  onStart?: () => void
  /** 纯点击空白：把播放头挪过去，跟拖框区分开。 */
  onTapFrame: (frame: number) => void
  /** 批量删：一次把框内的字幕行/空镜区间传下去（一条一条删会读到过期草稿）。 */
  onDeleteLines: (lineIds: string[]) => void
  onDeleteIntervals: (indexes: number[]) => void
  onMoveLine: (lineId: string, deltaFrames: number) => void
  onNudgeInterval: (index: number, deltaFrames: number) => void
}

export interface TimelineMarquee {
  /** 正在拖的框（轨道局部坐标）；null = 没在框。 */
  rect: MarqueeRect | null
  /** 框住的命中集合；松手后留着给 Delete 用，清空要显式 clear。 */
  selection: MarqueeSelection | null
  /** 空白处按下入口：true = 这次按下归框选，调用方别再走定位/新建。 */
  onPointerDown: (event: PointerEvent<HTMLDivElement>) => boolean
  onPointerMove: (event: PointerEvent<HTMLDivElement>) => void
  onPointerUp: (event: PointerEvent<HTMLDivElement>) => void
  onPointerCancel: () => void
  /** 清掉框和命中集合（取消多选）。 */
  clear: () => void
  /** Delete：命中项一起删。 */
  deleteSelection: () => void
  /** 整体平移，磁吸先不做；deltaFrames 由调用方算。 */
  moveSelection: (deltaFrames: number) => void
}

export function useTimelineMarquee(args: TimelineMarqueeArgs): TimelineMarquee {
  const dragRef = useRef<DragState | null>(null)
  const [rect, setRect] = useState<MarqueeRect | null>(null)
  const [selection, setSelection] = useState<MarqueeSelection | null>(null)

  function onPointerDown(event: PointerEvent<HTMLDivElement>): boolean {
    // 右键是菜单，不是框选
    if (event.button !== 0) return false
    if (!args.enabled) return false
    const target = event.target as HTMLElement
    if (target.closest(ITEM_SELECTOR)) return false
    const lane = target.closest('[data-lane]')?.getAttribute('data-lane') ?? ''
    if (!MARQUEE_LANES.includes(lane)) return false
    const track = args.trackRef.current
    if (!track) return false
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originFrame: args.frameAtClientX(event.clientX),
      dragging: false,
    }
    track.setPointerCapture(event.pointerId)
    return true
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>): void {
    const drag = dragRef.current
    const track = args.trackRef.current
    if (!drag || !track || event.pointerId !== drag.pointerId) return
    const moved = Math.max(Math.abs(event.clientX - drag.startX),
                           Math.abs(event.clientY - drag.startY))
    if (!drag.dragging) {
      if (moved < DRAG_THRESHOLD_PX) return
      drag.dragging = true
      args.onStart?.()
    }
    setRect(localRect(track, drag.startX, drag.startY, event.clientX, event.clientY))
    const currentFrame = args.frameAtClientX(event.clientX)
    const startFrame = Math.min(drag.originFrame, currentFrame)
    const endFrame = Math.max(drag.originFrame, currentFrame)
    const lanes = laneKeysBetween(track, Math.min(drag.startY, event.clientY),
                                  Math.max(drag.startY, event.clientY))
    const hit = hitTestMarquee({ blocks: args.blocks, lines: args.subtitles,
      startFrame, endFrame, lanes })
    // 原片轨上没有"块"：只框它时选中一截时间范围，交给删段入口处理
    const rangeOnly = hit.segments.length === 0 && hit.lines.length === 0
      && lanes.includes('source') && endFrame > startFrame
    setSelection(hit.segments.length > 0 || hit.lines.length > 0 || rangeOnly
      ? { ...hit, range: rangeOnly ? { startFrame, endFrame } : null }
      : null)
  }

  function onPointerUp(event: PointerEvent<HTMLDivElement>): void {
    const drag = dragRef.current
    if (!drag || event.pointerId !== drag.pointerId) return
    dragRef.current = null
    setRect(null)
    if (drag.dragging) return
    // 纯点击空白：定位播放头（拖框才算多选）
    setSelection(null)
    args.onTapFrame(drag.originFrame)
  }

  function onPointerCancel(): void {
    dragRef.current = null
    setRect(null)
  }

  function clear(): void {
    dragRef.current = null
    setRect(null)
    setSelection(null)
  }

  function deleteSelection(): void {
    if (!selection) return
    if (selection.lines.length > 0) args.onDeleteLines(selection.lines)
    // 删一段空镜会让后面的索引整体前移，所以空镜从后往前删
    const indexes = [...selection.segments].sort((a, b) => b - a)
    if (indexes.length > 0) args.onDeleteIntervals(indexes)
    setSelection(null)
  }

  function moveSelection(deltaFrames: number): void {
    if (!selection || deltaFrames === 0) return
    for (const lineId of selection.lines) args.onMoveLine(lineId, deltaFrames)
    for (const index of selection.segments) args.onNudgeInterval(index, deltaFrames)
  }

  return {
    rect, selection, onPointerDown, onPointerMove, onPointerUp, onPointerCancel,
    clear, deleteSelection, moveSelection,
  }
}
