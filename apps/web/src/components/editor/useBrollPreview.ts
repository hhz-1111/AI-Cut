/** 成片预览的 b-roll 边界切换：按源片真正呈现的帧时间切层，不让 React 慢一拍。
 *
 * 之前是 React 用 displaySec（30Hz）决定挂哪个 b-roll，换层时要等下一次渲染，
 * 空镜开头/结尾就会先画一帧旧画面。这里把"切层"改成读 video 的帧回调，在同一个
 * 回调里直接改 DOM 可见性；React 只负责把当前+下一条素材挂进 DOM。
 */

import { useCallback, useEffect, useLayoutEffect, useRef, type RefObject } from 'react'

import type { SegmentView } from './editorModel'
import { followLayer } from './compositeLayers'
import { loopFromInSec, previewKeyOf, sourceSecOfFrame } from './sourceTime'

export interface BrollPreviewArgs {
  videoRef: RefObject<HTMLVideoElement | null>
  /** 全部段（含保留原片）；这里只取有素材的空镜段。 */
  segments: SegmentView[]
  fps: number
  playing: boolean
  previewSec: number | null
  displaySec: number
  liveTimelineSec?: () => number | null
  /** 按素材、入点帧和素材原生 fps 取首帧封面 URL。 */
  posterUrlOf: (assetId: string, srcInFrame: number, srcFps: number | null) => string
}

export interface BrollPreview {
  /** `key` 是 `assetId@srcInFrame`：同一素材不同入点各挂一路 video。 */
  registerBroll: (key: string, node: HTMLVideoElement | null) => void
  posterRef: RefObject<HTMLDivElement | null>
  /** 素材加载/seek 完成后补一次；暂停/拖动时也走这个。 */
  applyNow: () => void
}

interface ActiveSegment {
  /** `assetId@srcInFrame`，和 CompositePhone 挂的 video 节点键一致。 */
  key: string
  assetId: string
  startSec: number
  endSec: number
  /** 素材原生入点帧 */
  srcInFrame: number
  /** 素材原生 fps；null = 元数据没到（退回旧口径，别算错帧） */
  srcFps: number | null
}

function isBroll(segment: SegmentView): boolean {
  return !segment.kept && !segment.missingAsset && Boolean(segment.assetId)
}

function activeOf(segment: SegmentView): ActiveSegment {
  return {
    key: previewKeyOf(segment.assetId, segment.srcInFrame),
    assetId: segment.assetId,
    startSec: segment.startSec,
    endSec: segment.endSec,
    srcInFrame: segment.srcInFrame,
    srcFps: segment.srcFps,
  }
}

/**
 * 段内第 sec 秒该放素材的哪一秒：从入点开始、到素材尾回入点循环。
 * 和出片 `graph._material_chain`（先 trim 入点再循环剩余段）同一口径；
 * 元数据没到时退回旧口径（入点帧 / 工程 fps）只为不把画面定位到 0。
 */
function targetOf(segment: ActiveSegment, sec: number, projectFps: number,
                  node: HTMLVideoElement): number {
  const inSec = sourceSecOfFrame(segment.srcInFrame, segment.srcFps)
    ?? segment.srcInFrame / (projectFps > 0 ? projectFps : 25)
  return loopFromInSec(Math.max(0, sec - segment.startSec), inSec, node.duration || 0)
}

export function useBrollPreview(args: BrollPreviewArgs): BrollPreview {
  const latest = useRef(args)
  latest.current = args
  const brolls = useRef<Map<string, HTMLVideoElement>>(new Map())
  const posterRef = useRef<HTMLDivElement | null>(null)
  // 每帧（rAF + rVFC 两路）都会走 applyAt：URL 只在"段变了"时拼一次，
  // 不再每帧拼两遍字符串（拼出来也还是同一个 URL，白费）。
  const posterCache = useRef<{ key: string; url: string } | null>(null)

  const segmentAt = useCallback((sec: number): ActiveSegment | null => {
    for (const segment of latest.current.segments) {
      if (isBroll(segment) && sec >= segment.startSec && sec < segment.endSec) {
        return activeOf(segment)
      }
    }
    return null
  }, [])

  const applyAt = useCallback((sec: number, playing: boolean) => {
    const current = latest.current
    const step = 1 / (current.fps > 0 ? current.fps : 25)
    // 出口只提前半帧，进口提前一帧半：浏览器在边界前最后一次 rAF 可能刚好差几毫秒，
    // 提前一帧半才能保证空镜第一帧画出来之前底层源片已经藏掉。
    let segment = segmentAt(sec + (playing ? 0.5 * step : 0))
    if (playing) {
      const upcoming = current.segments.find((row) => isBroll(row)
        && row.startSec > sec && row.startSec <= sec + 1.5 * step)
      if (upcoming) segment = activeOf(upcoming)
    }
    // 素材加载失败（文件被移动/格式不支持）：回退源片画面，别把底层藏掉后只剩黑屏
    if (segment && brolls.current.get(segment.key)?.error) segment = null
    const base = current.videoRef.current
    if (base) {
      const hidden = base.classList.contains('ed-phone-base-hidden')
      if (hidden !== Boolean(segment)) {
        base.classList.toggle('ed-phone-base-hidden', Boolean(segment))
      }
    }
    let activeReady = false
    for (const [key, node] of brolls.current) {
      const active = Boolean(segment && segment.key === key)
      if (!active) {
        if (node.classList.contains('ready')) node.classList.remove('ready')
        if (node.classList.contains('active')) node.classList.remove('active')
        if (!node.paused) node.pause()
        continue
      }
      const target = targetOf(segment!, sec, current.fps, node)
      const ready = node.readyState >= 2 && !node.seeking
        && Math.abs(node.currentTime - target) < 0.35
      if (ready !== node.classList.contains('ready')) {
        node.classList.toggle('ready', ready)
      }
      if (!node.classList.contains('active')) node.classList.add('active')
      followLayer(node, target, playing)
      activeReady = activeReady || ready
    }
    const poster = posterRef.current
    if (!poster) return
    if (segment) {
      const display = activeReady ? 'none' : ''
      if (poster.style.display !== display) poster.style.display = display
      if (!activeReady) {
        const key = segment.key
        const cached = posterCache.current
        const url = cached && cached.key === key
          ? cached.url
          : current.posterUrlOf(segment.assetId, segment.srcInFrame, segment.srcFps)
        if (!url) return // 版本还没问到：先不拼 URL，下一次渲染再补
        if (!cached || cached.key !== key) posterCache.current = { key, url }
        const image = `url("${url}")`
        if (poster.style.backgroundImage !== image) poster.style.backgroundImage = image
      }
    } else if (poster.style.display !== 'none') {
      poster.style.display = 'none'
    }
  }, [segmentAt])

  const applyNow = useCallback(() => {
    const current = latest.current
    applyAt(current.previewSec ?? current.displaySec,
      current.playing && current.previewSec === null)
  }, [applyAt])

  // 暂停/拖动/预览帧：时间或段变了就同步一次；播放中交给帧回调。
  // 用 layout effect：打开工程就停在空镜时，第一帧画之前先把底层源片藏掉。
  useLayoutEffect(() => {
    const current = latest.current
    if (current.playing && current.previewSec === null) return
    applyNow()
  }, [applyNow, args.displaySec, args.fps, args.playing, args.previewSec, args.segments])

  // 逐帧切层：rAF 在进口提前一帧半、出口提前半帧切，rVFC 再按呈现帧校准；
  // 不依赖 React 的 30Hz state，也不依赖 React 的 playing 状态（播放事件可能晚一拍）。
  useEffect(() => {
    const video = latest.current.videoRef.current
    if (!video) return
    let canceled = false
    let raf = 0
    let frame = 0
    let last = 0
    const read = () => latest.current.liveTimelineSec?.() ?? latest.current.displaySec
    const isPlaying = () => !video.paused && latest.current.previewSec === null
    const tick = (now: number) => {
      if (canceled) return
      // headless/高刷屏上 rAF 可能跑到几百 Hz；层切换 60Hz 就够，别把解码线程饿死。
      if (now - last >= 1000 / 60) {
        last = now
        applyAt(read(), isPlaying())
      }
      raf = requestAnimationFrame(tick)
    }
    const onFrame = () => {
      if (canceled) return
      applyAt(read(), isPlaying())
      frame = video.requestVideoFrameCallback(onFrame)
    }
    tick(performance.now())
    if (typeof video.requestVideoFrameCallback === 'function') {
      frame = video.requestVideoFrameCallback(onFrame)
    }
    return () => {
      canceled = true
      cancelAnimationFrame(raf)
      if (frame && typeof video.cancelVideoFrameCallback === 'function') {
        video.cancelVideoFrameCallback(frame)
      }
    }
  }, [applyAt, args.videoRef])

  const registerBroll = useCallback((key: string, node: HTMLVideoElement | null) => {
    if (node) brolls.current.set(key, node)
    else brolls.current.delete(key)
  }, [])

  return { registerBroll, posterRef, applyNow }
}
