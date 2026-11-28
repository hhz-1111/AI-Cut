/**
 * 时间轴手势：播放头拖动、空镜块整段移动、拖边修剪、空白拖新区间。
 * 拖动中只改本地预览，松手才提交；吸附由上层传入的 snap 决定，阈值按屏幕像素换算。
 */

import { useRef, useState, type PointerEvent, type RefObject } from 'react'
import { MIN_INTERVAL_FRAMES } from './intervalModel'
import { snapFrameTo, type SnapTarget, type StripBlock } from './stripModel'

type DragMode = 'none' | 'seek' | 'boundary' | 'create' | 'move' | 'pick'

interface DragState {
  mode: DragMode
  index?: number
  side?: 'start' | 'end'
  startX: number
  startFrame: number
  originStart: number
  originEnd: number
  moved: boolean
}

export interface TimelineDraft {
  startFrame: number
  endFrame: number
}

const IDLE_DRAG: DragState = {
  mode: 'none', startX: 0, startFrame: 0, originStart: 0, originEnd: 0, moved: false,
}
const DRAG_THRESHOLD_PX = 4

export interface TimelineDragArgs {
  blocks: StripBlock[]
  durationFrames: number
  /** 鼠标 x → 成片帧；由时间轴视口给（已按渲染帧换算并 clamp 到片长）。 */
  frameAtClientX: (clientX: number) => number
  canOperate: boolean
  /** 当前选中的区间：只有选中的块能拖动/拉边界，没选中的先选中。 */
  selectedIndex: number
  /** 吸附目标；TimelineStrip 按当前缩放算好阈值。 */
  snapTargets: SnapTarget[]
  snapThresholdFrames: number
  onSeekFrame: (frame: number) => void
  onPickSegment: (index: number) => void
  onBoundaryStart: () => void
  onBoundaryPreview: (index: number, side: 'start' | 'end', frame: number) => void
  onBoundaryCommit: () => void
  onMoveStart: (index: number) => void
  onMovePreview: (index: number, deltaFrames: number) => void
  onMoveCommit: () => void
  onAddRange: (startFrame: number, endFrame: number) => void
  onOpenMenu: (event: PointerEvent<HTMLDivElement> | React.MouseEvent, index: number) => void
  onChooseMaterial: (index: number) => void
}

export interface TimelineDrag {
  trackRef: RefObject<HTMLDivElement | null>
  draft: TimelineDraft | null
  snapFrame: number | null
  onPointerDown: (event: PointerEvent<HTMLDivElement>) => void
  onPointerMove: (event: PointerEvent<HTMLDivElement>) => void
  onPointerUp: (event: PointerEvent<HTMLDivElement>) => void
  onPointerCancel: () => void
  onContextMenu: (event: React.MouseEvent<HTMLDivElement>) => void
  onDoubleClick: (event: React.MouseEvent<HTMLDivElement>) => void
}

function handleOf(target: HTMLElement): { index: number; side: 'start' | 'end' } | null {
  const handle = target.closest('[data-handle]') as HTMLElement | null
  if (!handle) return null
  const index = Number(handle.dataset.seg)
  const side = handle.dataset.handle
  if (!Number.isFinite(index) || (side !== 'start' && side !== 'end')) return null
  return { index, side }
}

function segmentIndexAt(target: HTMLElement): number | null {
  const seg = target.closest('[data-seg]') as HTMLElement | null
  if (!seg) return null
  const index = Number(seg.dataset.seg)
  return Number.isFinite(index) ? index : null
}

export function useTimelineDrag(args: TimelineDragArgs): TimelineDrag {
  const dragRef = useRef<DragState>(IDLE_DRAG)
  const trackRef = useRef<HTMLDivElement>(null)
  const [draft, setDraft] = useState<TimelineDraft | null>(null)
  const [snapFrame, setSnapFrame] = useState<number | null>(null)

  function frameAtX(clientX: number): number {
    // 跟标尺/播放头共用同一套换算：画布比片子宽时点空白区会 clamp 到片尾
    return args.frameAtClientX(clientX)
  }

  /** 吸附时只排除正在拖的那块自己的边；同帧的邻居/字幕边界要保留，否则交界处吸不上。 */
  function snapFor(frame: number, excludeOwners: string[] = []) {
    const targets = excludeOwners.length === 0
      ? args.snapTargets
      : args.snapTargets.filter((target) =>
        !target.owner || !excludeOwners.includes(target.owner))
    return snapFrameTo(frame, targets, args.snapThresholdFrames)
  }

  function snappedFrame(frame: number, excludeOwners: string[] = []): number {
    const hit = snapFor(frame, excludeOwners)
    setSnapFrame(hit.hit ? hit.frame : null)
    return hit.hit ? hit.frame : frame
  }

  /** 空白拖新空镜：两条边各自吸；吸成反区间就退回原始边界。 */
  function snapRange(startFrame: number, endFrame: number): TimelineDraft {
    const startHit = snapFor(startFrame)
    const endHit = snapFor(endFrame)
    const start = startHit.hit ? startHit.frame : startFrame
    const end = endHit.hit ? endHit.frame : endFrame
    if (start >= end) {
      setSnapFrame(null)
      return { startFrame, endFrame }
    }
    const hit = startHit.hit ? startHit : endHit.hit ? endHit : null
    setSnapFrame(hit ? hit.frame : null)
    return { startFrame: start, endFrame: end }
  }

  function seekAtX(clientX: number): void {
    args.onSeekFrame(snappedFrame(frameAtX(clientX)))
  }

  function startBoundary(event: PointerEvent<HTMLDivElement>, index: number,
                        side: 'start' | 'end'): void {
    const block = args.blocks[index]
    dragRef.current = {
      mode: 'boundary', index, side,
      startX: event.clientX, startFrame: frameAtX(event.clientX),
      originStart: block?.startFrame ?? 0, originEnd: block?.endFrame ?? 0, moved: false,
    }
    args.onBoundaryStart()
    event.preventDefault()
  }

  function startMove(event: PointerEvent<HTMLDivElement>, index: number): void {
    const block = args.blocks[index]
    if (!block) return
    dragRef.current = {
      mode: 'move', index,
      startX: event.clientX, startFrame: frameAtX(event.clientX),
      originStart: block.startFrame, originEnd: block.endFrame, moved: false,
    }
    args.onMoveStart(index)
    event.preventDefault()
  }

  /** 不能编辑（看片模式）时点块：只选中，播放头不动。 */
  function pickSegment(event: PointerEvent<HTMLDivElement>, index: number): void {
    dragRef.current = {
      mode: 'pick', index,
      startX: event.clientX, startFrame: frameAtX(event.clientX),
      originStart: 0, originEnd: 0, moved: false,
    }
    event.preventDefault()
  }

  function downOnTrack(event: PointerEvent<HTMLDivElement>, target: HTMLElement): void {
    const lane = target.closest('[data-lane]')?.getAttribute('data-lane') ?? ''
    const index = segmentIndexAt(target)
    const startFrame = frameAtX(event.clientX)
    // 只有标尺/轨道外的空白能起播放头手势；轨道内只操作块，不 seek（用户 2026-11-22）。
    // 以前在轨道里按下会 seek，拖边界时手一抖就变成拖播放头。
    const seekZone = lane === '' || lane === 'ruler'
    if (!seekZone) {
      if (lane === 'subtitle') return
      if (lane === 'broll' && index !== null) {
        // 只有已选中的块能拖/拉边界；点未选中的块先选中（播放头不动）。
        if (args.canOperate && index === args.selectedIndex) startMove(event, index)
        else pickSegment(event, index)
        return
      }
      if (args.canOperate && lane === 'broll') {
        dragRef.current = {
          mode: 'create', startX: event.clientX, startFrame,
          originStart: startFrame, originEnd: startFrame, moved: false,
        }
      }
      // 原片/原声/BGM/音效轨：空白处和块上都不接管，交给各轨自己的手势
      return
    }
    seekAtX(event.clientX)
    dragRef.current = {
      mode: 'seek', startX: event.clientX, startFrame,
      originStart: startFrame, originEnd: startFrame, moved: false,
    }
  }

  function onPointerDown(event: PointerEvent<HTMLDivElement>): void {
    const target = event.target as HTMLElement
    trackRef.current?.setPointerCapture(event.pointerId)
    const handle = args.canOperate ? handleOf(target) : null
    if (handle) {
      startBoundary(event, handle.index, handle.side)
      return
    }
    downOnTrack(event, target)
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>): void {
    const drag = dragRef.current
    if (drag.mode === 'none') return
    if (drag.mode === 'pick') return
    if (Math.abs(event.clientX - drag.startX) > DRAG_THRESHOLD_PX) drag.moved = true
    const frame = frameAtX(event.clientX)
    if (drag.mode === 'boundary' && drag.index !== undefined && drag.side) {
      const owner = args.blocks[drag.index]?.key
      args.onBoundaryPreview(drag.index, drag.side,
        snappedFrame(frame, owner ? [owner] : []))
      return
    }
    if (drag.mode === 'move' && drag.index !== undefined) {
      const rawDelta = frame - drag.startFrame
      const nextStart = drag.originStart + rawDelta
      const nextEnd = drag.originEnd + rawDelta
      const exclude = [args.blocks[drag.index]?.key ?? '']
      const startHit = snapFor(nextStart, exclude)
      const endHit = snapFor(nextEnd, exclude)
      const startFix = startHit.hit ? startHit.frame - nextStart : null
      const endFix = endHit.hit ? endHit.frame - nextEnd : null
      let delta = rawDelta
      if (startFix !== null && (endFix === null || Math.abs(startFix) <= Math.abs(endFix))) {
        delta += startFix
        setSnapFrame(startHit.frame)
      } else if (endFix !== null) {
        delta += endFix
        setSnapFrame(endHit.frame)
      } else {
        setSnapFrame(null)
      }
      args.onMovePreview(drag.index, delta)
      return
    }
    if (drag.mode === 'create') {
      setDraft(snapRange(Math.min(drag.startFrame, frame), Math.max(drag.startFrame, frame)))
      return
    }
    seekAtX(event.clientX)
  }

  function onPointerUp(event: PointerEvent<HTMLDivElement>): void {
    const drag = dragRef.current
    dragRef.current = IDLE_DRAG
    setSnapFrame(null)
    if (drag.mode === 'boundary') {
      args.onBoundaryCommit()
      return
    }
    if (drag.mode === 'pick') {
      if (!drag.moved && drag.index !== undefined) args.onPickSegment(drag.index)
      return
    }
    if (drag.mode === 'move') {
      if (!drag.moved && drag.index !== undefined) args.onPickSegment(drag.index)
      else args.onMoveCommit()
      return
    }
    if (drag.mode === 'create') {
      setDraft(null)
      const frame = frameAtX(event.clientX)
      const range = snapRange(Math.min(drag.startFrame, frame), Math.max(drag.startFrame, frame))
      if (range.endFrame - range.startFrame >= MIN_INTERVAL_FRAMES) {
        args.onAddRange(range.startFrame, range.endFrame)
      }
      setSnapFrame(null)
      return
    }
    if (drag.mode === 'seek' && !drag.moved && drag.index !== undefined) {
      args.onPickSegment(drag.index)
    }
  }

  function onPointerCancel(): void {
    const drag = dragRef.current
    dragRef.current = IDLE_DRAG
    setDraft(null)
    setSnapFrame(null)
    if (drag.mode === 'boundary') args.onBoundaryCommit()
    if (drag.mode === 'move') args.onMoveCommit()
  }

  function onContextMenu(event: React.MouseEvent<HTMLDivElement>): void {
    const index = segmentIndexAt(event.target as HTMLElement)
    if (index === null) return
    event.preventDefault()
    args.onOpenMenu(event, index)
  }

  function onDoubleClick(event: React.MouseEvent<HTMLDivElement>): void {
    const index = segmentIndexAt(event.target as HTMLElement)
    if (index === null) return
    event.preventDefault()
    args.onChooseMaterial(index)
  }

  return {
    trackRef, draft, snapFrame,
    onPointerDown, onPointerMove, onPointerUp, onPointerCancel,
    onContextMenu, onDoubleClick,
  }
}
