/**
 * 字幕轨手势：拖块整条平移、拖两头改长短、空白处横向拖出新字条。
 * 单独一层是因为字幕轨是"编辑字幕"的手势，不能和播放头/区间手势抢；拖动中只改本地预览，松手才提交一次。
 */

import { useRef, useState, type PointerEvent, type RefObject } from 'react'
import { clamp } from '../../lib/format'
import { MIN_LINE_FRAMES } from './subtitleModel'
import {
  frameAtRatio, ratioAt, snapFrameTo, type SnapTarget, type SubtitleStripBlock,
} from './stripModel'

/** 指针挪超过这么多像素才算拖，否则当一次点击（点块只选中，不动播放头）。 */
const DRAG_THRESHOLD_PX = 4

export interface SubtitleLaneDraft {
  kind: 'move' | 'create' | 'resize'
  /** move/resize 是被动的那条；create 的新 id 由数据层生成。 */
  lineId: string | null
  startFrame: number
  endFrame: number
  /** 预览位置已经贴上某条空镜边界，用来给块/手柄加磁吸提示。 */
  snapped: boolean
}

interface Gesture {
  mode: 'none' | 'move' | 'create' | 'resize' | 'pick'
  lineId?: string
  edge?: 'start' | 'end'
  startX: number
  /** 指针按下处对应的帧：move 先按它算平移量，resize 按它算新边界。 */
  startFrame: number
  originStart: number
  originEnd: number
  anchorFrame: number
  /** resize 的可用范围：起点不早于左邻尾，终点不晚于右邻头。 */
  minStart?: number
  maxEnd?: number
  moved: boolean
}

const IDLE_GESTURE: Gesture = {
  mode: 'none',
  startX: 0,
  startFrame: 0,
  originStart: 0,
  originEnd: 0,
  anchorFrame: 0,
  minStart: 0,
  maxEnd: 0,
  moved: false,
}

export interface SubtitleLaneDragArgs {
  blocks: SubtitleStripBlock[]
  /** 吸附目标（空镜边/字幕边/片头尾）。 */
  snapTargets: SnapTarget[]
  snapThresholdFrames: number
  durationFrames: number
  /** 当前选中的字幕行：只有选中那条能拖动/拉边界，没选中的先选中。 */
  selectedId: string | null
  onSelectLine: (lineId: string) => void
  onActivateLine: (startFrame: number) => void
  onClearSelection: () => void
  onMoveLine: (lineId: string, deltaFrames: number) => void
  onAddLineRange: (startFrame: number, endFrame: number) => void
  onResizeLine: (lineId: string, edge: 'start' | 'end', frame: number) => void
}

export interface SubtitleLaneDrag {
  laneRef: RefObject<HTMLDivElement | null>
  draft: SubtitleLaneDraft | null
  onPointerDown: (event: PointerEvent<HTMLDivElement>) => void
  onPointerMove: (event: PointerEvent<HTMLDivElement>) => void
  onPointerUp: (event: PointerEvent<HTMLDivElement>) => void
  onPointerCancel: () => void
}

/** 改长短时不能被邻居压住：起点至少让到左邻尾，终点最多到右邻头（和数据层同一套规则）。 */
function neighborBounds(blocks: SubtitleStripBlock[], line: SubtitleStripBlock) {
  let minStart = 0
  let maxEnd = Number.MAX_SAFE_INTEGER
  for (const block of blocks) {
    if (block.key === line.key) continue
    if (block.endFrame <= line.startFrame) minStart = Math.max(minStart, block.endFrame)
    if (block.startFrame >= line.endFrame) maxEnd = Math.min(maxEnd, block.startFrame)
  }
  return { minStart, maxEnd }
}

/** 平移时两条边都试着吸空镜边界，取吸得更近的那条整体跟过去，避免两条边互相打架。 */
function snapShift(
  startFrame: number,
  endFrame: number,
  snap: (frame: number) => number,
): { delta: number; snapped: boolean } {
  const startFix = snap(startFrame) - startFrame
  const endFix = snap(endFrame) - endFrame
  if (startFix === 0 && endFix === 0) return { delta: 0, snapped: false }
  if (endFix === 0 || (startFix !== 0 && Math.abs(startFix) <= Math.abs(endFix))) {
    return { delta: startFix, snapped: true }
  }
  return { delta: endFix, snapped: true }
}

/** 空白拖新建：两条边各自吸；吸成反区间就退回没吸附的长度。 */
function snapRange(
  startFrame: number,
  endFrame: number,
  snap: (frame: number) => number,
): { startFrame: number; endFrame: number; snapped: boolean } {
  const start = snap(startFrame)
  const end = snap(endFrame)
  if (start >= end) return { startFrame, endFrame, snapped: false }
  return { startFrame: start, endFrame: end, snapped: start !== startFrame || end !== endFrame }
}

export function useSubtitleLaneDrag(args: SubtitleLaneDragArgs): SubtitleLaneDrag {
  const laneRef = useRef<HTMLDivElement>(null)
  const gestureRef = useRef<Gesture>(IDLE_GESTURE)
  const [draft, setDraft] = useState<SubtitleLaneDraft | null>(null)

  function laneRect(): DOMRect | null {
    return laneRef.current?.getBoundingClientRect() ?? null
  }

  function frameAtX(clientX: number): number {
    return frameAtRatio(ratioAt(clientX, laneRect()), args.durationFrames)
  }

  function snapFrame(frame: number): number {
    const gesture = gestureRef.current
    const line = gesture.lineId
      ? args.blocks.find((block) => block.key === gesture.lineId)
      : undefined
    // 拖自己时排除自己的两条边，否则小幅拖动会被自己吸住，根本动不了。
    const targets = line
      ? args.snapTargets.filter((target) => target.owner !== `sub-${line.key}`)
      : args.snapTargets
    return snapFrameTo(frame, targets, args.snapThresholdFrames).frame
  }

  /** 算一次手势的当前预览；松手时也用它算最终提交值，保证"看到的"就是"提交的"。 */
  function resolveAt(clientX: number, gesture: Gesture): SubtitleLaneDraft | null {
    const frame = frameAtX(clientX)
    if (gesture.mode === 'create') {
      const low = Math.min(gesture.anchorFrame, frame)
      const high = Math.max(gesture.anchorFrame, frame)
      return { kind: 'create', lineId: null, ...snapRange(low, high, snapFrame) }
    }
    if (gesture.mode === 'resize' && gesture.lineId && gesture.edge) {
      const raw = frameAtX(clientX)
      const snapped = snapFrame(raw)
      if (gesture.edge === 'start') {
        const start = clamp(snapped, gesture.minStart ?? 0, gesture.originEnd - MIN_LINE_FRAMES)
        return {
          kind: 'resize', lineId: gesture.lineId, startFrame: start,
          endFrame: gesture.originEnd, snapped: snapped !== raw && start === snapped,
        }
      }
      const end = clamp(
        snapped, gesture.originStart + MIN_LINE_FRAMES, gesture.maxEnd ?? Number.MAX_SAFE_INTEGER,
      )
      return {
        kind: 'resize', lineId: gesture.lineId, startFrame: gesture.originStart,
        endFrame: end, snapped: snapped !== raw && end === snapped,
      }
    }
    if (gesture.mode !== 'move' || !gesture.lineId) return null
    const rawDelta = frame - gesture.startFrame
    const shifted = snapShift(gesture.originStart + rawDelta, gesture.originEnd + rawDelta, snapFrame)
    const delta = clamp(
      rawDelta + shifted.delta, -gesture.originStart, args.durationFrames - gesture.originEnd,
    )
    return {
      kind: 'move',
      lineId: gesture.lineId,
      startFrame: gesture.originStart + delta,
      endFrame: gesture.originEnd + delta,
      snapped: shifted.snapped && rawDelta + shifted.delta === delta,
    }
  }

  /** 按在左右小柄上：进入改长短模式，右侧跟着选中这条（手柄只给选中的块画）。 */
  function beginResize(
    handle: HTMLElement,
    event: PointerEvent<HTMLDivElement>,
    startFrame: number,
  ) {
    const line = args.blocks.find((block) => block.key === handle.dataset.lineId)
    if (!line) return
    const bounds = neighborBounds(args.blocks, line)
    gestureRef.current = {
      mode: 'resize', lineId: line.key,
      edge: handle.dataset.subHandle === 'end' ? 'end' : 'start',
      startX: event.clientX, startFrame,
      originStart: line.startFrame, originEnd: line.endFrame,
      minStart: bounds.minStart, maxEnd: Math.min(bounds.maxEnd, args.durationFrames),
      anchorFrame: startFrame, moved: false,
    }
    args.onSelectLine(line.key)
  }

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    const lane = laneRef.current
    if (!lane) return
    // 手势在字幕轨内部消化，不让外层时间轴的播放头/区间手势接管
    event.stopPropagation()
    const target = event.target as HTMLElement
    const startFrame = frameAtX(event.clientX)
    lane.setPointerCapture(event.pointerId)
    const handle = target.closest('[data-sub-handle]') as HTMLElement | null
    if (handle) {
      beginResize(handle, event, startFrame)
      return
    }
    const clip = target.closest('[data-line-id]') as HTMLElement | null
    const line = clip ? args.blocks.find((block) => block.key === clip.dataset.lineId) : undefined
    if (!line) {
      gestureRef.current = {
        mode: 'create', startX: event.clientX, startFrame,
        originStart: startFrame, originEnd: startFrame, anchorFrame: startFrame, moved: false,
      }
      args.onClearSelection()
      return
    }
    if (line.key !== args.selectedId) {
      // 先选中：未选中的块只选中，不允许直接拖（用户 2026-11-26）。
      args.onSelectLine(line.key)
      gestureRef.current = {
        mode: 'pick', lineId: line.key, startX: event.clientX, startFrame,
        originStart: line.startFrame, originEnd: line.endFrame, anchorFrame: startFrame,
        moved: false,
      }
      return
    }
    gestureRef.current = {
      mode: 'move', lineId: line.key, startX: event.clientX, startFrame,
      originStart: line.startFrame, originEnd: line.endFrame, anchorFrame: startFrame, moved: false,
    }
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    const gesture = gestureRef.current
    if (gesture.mode === 'none') return
    event.stopPropagation()
    if (gesture.mode === 'pick') return
    if (Math.abs(event.clientX - gesture.startX) > DRAG_THRESHOLD_PX) gesture.moved = true
    if (!gesture.moved) return
    const next = resolveAt(event.clientX, gesture)
    if (next) setDraft(next)
  }

  function onPointerUp(event: PointerEvent<HTMLDivElement>) {
    event.stopPropagation()
    const gesture = gestureRef.current
    gestureRef.current = IDLE_GESTURE
    if (laneRef.current?.hasPointerCapture(event.pointerId)) {
      laneRef.current.releasePointerCapture(event.pointerId)
    }
    setDraft(null)
    if (gesture.mode === 'none') return
    if (!gesture.moved) {
      // 点块只选中（pointerdown 已经选过了），不再把播放头挪到块首（用户 2026-11-22）。
      return
    }
    const final = resolveAt(event.clientX, gesture)
    if (!final) return
    if (final.kind === 'create') {
      if (final.endFrame - final.startFrame >= MIN_LINE_FRAMES) {
        args.onAddLineRange(final.startFrame, final.endFrame)
      }
      return
    }
    if (final.kind === 'resize') {
      if (!final.lineId || !gesture.edge) return
      const frame = gesture.edge === 'start' ? final.startFrame : final.endFrame
      const origin = gesture.edge === 'start' ? gesture.originStart : gesture.originEnd
      if (frame !== origin) args.onResizeLine(final.lineId, gesture.edge, frame)
      return
    }
    if (final.lineId && final.startFrame !== gesture.originStart) {
      args.onMoveLine(final.lineId, final.startFrame - gesture.originStart)
    }
  }

  function onPointerCancel() {
    gestureRef.current = IDLE_GESTURE
    setDraft(null)
  }

  return { laneRef, draft, onPointerDown, onPointerMove, onPointerUp, onPointerCancel }
}
