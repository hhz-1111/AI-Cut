/**
 * 时间轴新视口：默认 fit 全片，Ctrl/⌘+滚轮以鼠标为锚点缩放。
 * 几何只用「帧 → 百分比」：所有轨道都在同一个 canvasWidth 里，缩放只改 canvasWidth。
 * 不在这里存任何文档状态；播放头/选中都在上层。
 *
 * 缩放区间 [minZoom, maxZoom]：
 *   · minZoom 让一屏最多看 MIN_VISIBLE_MINUTES 分钟——片子再长也能一直往左拉；
 *   · maxZoom 固定 1 帧 8px，给逐帧微调；
 *   · fit（双击/右键/Shift+Z）永远是 zoom=1 = 全片铺满，和以前的 1.0× 一个意思。
 */

import {
  useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject,
} from 'react'

/** 最大放大到 1 帧 8px：30fps 约 240px/s，够做帧级微调。 */
const MAX_FRAME_PX = 8
/** 缩放下限：一屏放得下多少分钟。想改"最小能拉多小"只改这一个数。 */
export const MIN_VISIBLE_MINUTES = 30
/** 适配全片：1 屏 = 整条片子（以前 MIN_ZOOM=1 的那个 1×）。 */
const FIT_ZOOM = 1
const ZOOM_STEP = 1.6

export interface TimelineViewportV2 {
  scrollRef: RefObject<HTMLDivElement | null>
  /** 轨道内容（宽 = canvasWidth），用来算鼠标落在第几帧。 */
  contentRef: RefObject<HTMLDivElement | null>
  viewportWidth: number
  zoom: number
  /** 缩放区间：minZoom 一屏 MIN_VISIBLE_MINUTES 分钟，maxZoom 一帧 8px。 */
  minZoom: number
  maxZoom: number
  /** 画布宽：永远 ≥ 可视宽（zoom<1 时右边是"片尾之后的空白时间轴"）。 */
  canvasWidth: number
  /** 片子实际占的宽（px）：zoom<1 时 < canvasWidth，靠左。 */
  filmWidth: number
  /** 渲染/标尺/百分比换算用的总帧数：≥ durationFrames（片尾之后的空白算进去）。 */
  renderFrames: number
  pxPerFrame: number
  canZoomIn: boolean
  canZoomOut: boolean
  fit: () => void
  zoomIn: () => void
  zoomOut: () => void
  /** 滚轮缩放：以鼠标位置为锚点。factor > 1 放大，< 1 缩小。 */
  zoomAtClientX: (clientX: number, factor: number) => void
  frameAtClientX: (clientX: number) => number
  scrollToFrame: (frame: number, align?: 'center' | 'start') => void
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

/** 监听滚动容器宽度；时间轴内容宽度 = 可视宽度 × zoom。 */
function useViewportWidth(ref: RefObject<HTMLDivElement | null>): number {
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const node = ref.current
    if (!node) return
    setWidth(node.clientWidth)
    const observer = new ResizeObserver((entries) => {
      setWidth(entries[0]?.contentRect.width ?? 0)
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [ref])
  return width
}

interface Anchor {
  frame: number
  offset: number
}

export function useTimelineViewportV2(
  durationFrames: number,
  currentFrame: number,
  playing: boolean,
  fps = 30,
): TimelineViewportV2 {
  const scrollRef = useRef<HTMLDivElement>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const viewportWidth = useViewportWidth(scrollRef)
  const [zoom, setZoom] = useState(FIT_ZOOM)
  const anchorRef = useRef<Anchor | null>(null)
  const safeWidth = Math.max(1, viewportWidth)
  const safeFrames = Math.max(1, durationFrames)
  const safeFps = fps > 0 ? fps : 30
  // 一屏 30 分钟对应的缩放；片子比 30 分钟还短时不能超过 1（fit 就是最小）
  const minZoom = Math.min(FIT_ZOOM, safeFrames / (MIN_VISIBLE_MINUTES * 60 * safeFps))
  const maxZoom = Math.max(FIT_ZOOM, (MAX_FRAME_PX * safeFrames) / safeWidth)
  // 片子那一截的宽度；画布至少铺满一屏，右边多出来的就是片尾之后的空白时间轴
  const filmWidth = Math.max(1, Math.round(safeWidth * zoom))
  const canvasWidth = Math.max(safeWidth, filmWidth)
  const pxPerFrame = filmWidth / safeFrames
  // 标尺/轨道百分比用：把片尾之后的空白也算成帧
  const renderFrames = Math.max(safeFrames, Math.round(canvasWidth / pxPerFrame))

  useEffect(() => {
    setZoom((value) => clamp(value, minZoom, maxZoom))
  }, [maxZoom, minZoom])

  const frameAtClientX = useCallback((clientX: number): number => {
    const node = contentRef.current
    if (!node || durationFrames <= 0) return 0
    // 用画布自己的 rect 换算渲染帧，再按真实片长 clamp：片尾之后的空白区点不出片外帧号
    const rect = node.getBoundingClientRect()
    if (rect.width <= 0) return 0
    const ratio = clamp((clientX - rect.left) / rect.width, 0, 1)
    return clamp(Math.round(ratio * renderFrames), 0, durationFrames)
  }, [durationFrames, renderFrames])

  const scrollToFrame = useCallback((frame: number, align: 'center' | 'start' = 'center') => {
    const node = scrollRef.current
    if (!node) return
    const ratio = clamp(frame / renderFrames, 0, 1)
    const x = ratio * canvasWidth
    const left = align === 'center' ? x - node.clientWidth / 2 : x
    node.scrollLeft = clamp(left, 0, Math.max(0, canvasWidth - node.clientWidth))
  }, [canvasWidth, renderFrames])

  // 缩放后把锚点帧还原到原来的屏幕位置，避免“越缩放越跑”。
  useLayoutEffect(() => {
    const anchor = anchorRef.current
    if (!anchor) return
    const node = scrollRef.current
    anchorRef.current = null
    if (!node) return
    const x = (anchor.frame / renderFrames) * canvasWidth
    node.scrollLeft = clamp(x - anchor.offset, 0, Math.max(0, canvasWidth - node.clientWidth))
  }, [canvasWidth, renderFrames])

  const zoomAtClientX = useCallback((clientX: number, factor: number) => {
    const node = scrollRef.current
    if (!node) return
    const rect = node.getBoundingClientRect()
    const offset = clamp(clientX - rect.left, 0, rect.width)
    const frame = frameAtClientX(clientX)
    const next = clamp(zoom * factor, minZoom, maxZoom)
    if (Math.abs(next - zoom) < 0.001) return
    anchorRef.current = { frame, offset }
    setZoom(next)
  }, [frameAtClientX, maxZoom, minZoom, zoom])

  const zoomIn = useCallback(() => {
    const node = scrollRef.current
    if (!node) return
    const rect = node.getBoundingClientRect()
    zoomAtClientX(rect.left + rect.width / 2, ZOOM_STEP)
  }, [zoomAtClientX])

  const zoomOut = useCallback(() => {
    const node = scrollRef.current
    if (!node) return
    const rect = node.getBoundingClientRect()
    zoomAtClientX(rect.left + rect.width / 2, 1 / ZOOM_STEP)
  }, [zoomAtClientX])

  const fit = useCallback(() => {
    anchorRef.current = null
    setZoom(FIT_ZOOM)
    const node = scrollRef.current
    if (node) node.scrollLeft = 0
  }, [])

  // 播放时播放头跑出视野才跟随；编辑时不抢滚动。
  useEffect(() => {
    if (!playing) return
    const node = scrollRef.current
    if (!node) return
    const x = (currentFrame / renderFrames) * canvasWidth
    const margin = 40
    if (x < node.scrollLeft + margin) node.scrollLeft = Math.max(0, x - margin)
    else if (x > node.scrollLeft + node.clientWidth - margin) {
      node.scrollLeft = x - node.clientWidth + margin
    }
  }, [canvasWidth, currentFrame, playing, renderFrames])

  return {
    scrollRef, contentRef, viewportWidth, zoom, minZoom, maxZoom,
    canvasWidth, filmWidth, renderFrames, pxPerFrame,
    canZoomIn: zoom < maxZoom - 0.001,
    canZoomOut: zoom > minZoom + 0.001,
    fit, zoomIn, zoomOut, zoomAtClientX, frameAtClientX, scrollToFrame,
  }
}
