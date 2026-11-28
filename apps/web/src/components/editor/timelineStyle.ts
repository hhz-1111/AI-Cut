/**
 * 时间轴轨道高度：DOM 和 CSS 共用一套值，别两边各写一份。
 * 按 Dock 高度分档（交接文档 §3.4）：Dock 高 ≥320 用默认，矮于 320 用紧凑档；
 * 6 条轨全展开在 320 高的 Dock 里刚好放下，矮屏再挤会把预览压没。
 */

import { useEffect, useState, type CSSProperties, type RefObject } from 'react'

interface TrackHeights {
  ruler: number
  subtitle: number
  broll: number
  source: number
  voice: number
  bgm: number
  sfx: number
}

const DEFAULT_HEIGHTS: TrackHeights = {
  ruler: 22, subtitle: 34, broll: 66, source: 48, voice: 28, bgm: 38, sfx: 30,
}

const COMPACT_HEIGHTS: TrackHeights = {
  ruler: 20, subtitle: 28, broll: 52, source: 38, voice: 22, bgm: 30, sfx: 24,
}

/** Dock 高到这个值就用默认档。 */
const DEFAULT_DOCK_HEIGHT = 320

export function timelineHeights(dockHeight: number): CSSProperties {
  const short = dockHeight > 0 && dockHeight < DEFAULT_DOCK_HEIGHT
  const heights = short ? COMPACT_HEIGHTS : DEFAULT_HEIGHTS
  return {
    '--tl-ruler-h': `${heights.ruler}px`,
    '--tl-sub-h': `${heights.subtitle}px`,
    '--tl-broll-h': `${heights.broll}px`,
    '--tl-source-h': `${heights.source}px`,
    '--tl-voice-h': `${heights.voice}px`,
    '--tl-bgm-h': `${heights.bgm}px`,
    '--tl-sfx-h': `${heights.sfx}px`,
  } as CSSProperties
}

/** 量 Dock 卡片的真实高度：拖分隔条时轨道高度跟着换档，别用 localStorage 猜。
 *  用 border-box 高度：clientHeight/contentRect 会把 1px 边框扣掉，320 的 Dock 量成 318 就换错档。 */
export function useDockHeight(ref: RefObject<HTMLDivElement | null>): number {
  const [height, setHeight] = useState(0)
  useEffect(() => {
    const node = ref.current
    if (!node) return
    setHeight(node.offsetHeight)
    const observer = new ResizeObserver((entries) => {
      const borderBox = entries[0]?.borderBoxSize?.[0]?.blockSize
      setHeight(borderBox ?? node.offsetHeight)
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [ref])
  return height
}
