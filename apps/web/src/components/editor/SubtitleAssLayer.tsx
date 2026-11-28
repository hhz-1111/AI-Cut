/**
 * 用 JASSUB（libass 的 WASM 版）画字幕预览：预览和出片共用同一个渲染器、同一份 ASS。
 *
 * 时间由外面喂（时间轴秒数）；播放中优先用 `liveTimeSec()` 读视频真实 currentTime
 * （timeupdate 只有 4Hz，拿它画动画会一顿一顿）。失败时回调 `onUnavailable` 退回 DOM 预览。
 *
 * ⚠️ canvas 由这个文件自己建、自己挂：JASSUB 的 `destroy()` 会把它手里的 canvas 从 DOM
 * 里 remove。canvas 若归 React 管，React 随后 removeChild 找不到节点，整棵树崩成白屏。
 */

import { useCallback, useEffect, useRef, useState, type CSSProperties, type RefObject } from 'react'
import { fontFileUrl } from '../../api/client'
import { JASSUB_ASSETS, loadJassub } from '../../lib/jassubLoader'

export interface SubtitleAssLayerProps {
  /** 后端生成的 ASS 文本；null/空串就不画。 */
  ass: string | null
  /** 时间轴上的秒数（不是段内秒数）。 */
  timeSec: number
  /** 播放中时用这个读实时时间；不传就只按 timeSec 画。 */
  liveTimeSec?: () => number | null
  playing: boolean
  /** 字体 label（`GET /api/fonts` 里的 label），用来把字体文件传给 libass。 */
  fontLabel: string
  className?: string
  onUnavailable?: () => void
}

interface JassubLike {
  ready: Promise<void>
  /** 纯 canvas 模式的公开入口；time 单位是秒。 */
  manualRender: (data: {
    mediaTime: number
    width: number
    height: number
    expectedDisplayTime: number
  }, repaint?: boolean) => Promise<void>
  renderer: {
    setTrack: (content: string) => Promise<void>
    _resizeCanvas: (width: number, height: number,
                    videoWidth: number, videoHeight: number) => Promise<void>
  }
  destroy: () => Promise<void>
}

type JassubCtor = new (options: Record<string, unknown>) => JassubLike

/** props 的 ref 镜像：JASSUB 的回调和动画帧里不能读到渲染那一刻的旧值。 */
interface LayerState {
  assRef: RefObject<string | null>
  timeRef: RefObject<number>
  liveTimeRef: RefObject<(() => number | null) | undefined>
  unavailableRef: RefObject<(() => void) | undefined>
  drawingRef: RefObject<boolean>
  lastDrawRef: RefObject<number>
}

// 铺满父元素；canvas 的 .ed-ass-canvas 再铺满容器。inline 写死，不动 editor.css。
const CONTAINER_STYLE: CSSProperties = {
  position: 'absolute', inset: 0, width: '100%', height: '100%', pointerEvents: 'none',
}

//: 渲染缓冲尺寸（9:16，和成片预览手机同比例）；固定值，换屏幕大小预览也一样。
const RENDER_WIDTH = 540
const RENDER_HEIGHT = 960

/** 播放中重画的最小间隔：60fps 对字幕没意义，30fps 够了，也省 wasm 的活。 */
const MIN_REDRAW_SEC = 1 / 30
/** wasm 起不来的兜底时间：超时就退回 DOM 预览，别让用户一直看空白。 */
const READY_TIMEOUT_MS = 8000

export function SubtitleAssLayer(props: SubtitleAssLayerProps) {
  const { ass, timeSec, liveTimeSec, playing, fontLabel, className, onUnavailable } = props
  const containerRef = useRef<HTMLDivElement>(null)
  const instanceRef = useRef<JassubLike | null>(null)
  const state = useLayerState(ass, timeSec, liveTimeSec, onUnavailable)
  const [ready, setReady] = useState(false)
  const [failed, setFailed] = useState(false)
  const reportUnavailable = useCallback(() => {
    setFailed(true)
    state.unavailableRef.current?.()
  }, [state.unavailableRef])
  const drawAt = useDrawAt(instanceRef, state)
  useJassubInstance({
    containerRef, className, fontLabel, instanceRef, setReady,
    assRef: state.assRef, timeRef: state.timeRef, drawAt, reportUnavailable,
  })
  useTrackSync(instanceRef, ready, ass, state.timeRef, drawAt, reportUnavailable)
  useTimeDraw(ready, timeSec, playing, state, drawAt)
  if (failed) return null
  return <div ref={containerRef} style={CONTAINER_STYLE} />
}

interface InstanceOptions {
  instanceRef: RefObject<JassubLike | null>
  setReady: (ready: boolean) => void
  containerRef: RefObject<HTMLDivElement | null>
  className?: string
  fontLabel: string
  assRef: RefObject<string | null>
  timeRef: RefObject<number>
  drawAt: (timeSec: number) => void
  reportUnavailable: () => void
}

/** 一字体一个实例（libass 的字体是创建时注册的）；字体换了就整个重建。 */
function useJassubInstance(options: InstanceOptions): void {
  const { containerRef, className, fontLabel, assRef, timeRef, instanceRef, setReady,
    drawAt, reportUnavailable } = options
  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    return runJassubSession({
      container, className, fontLabel, ass: assRef.current ?? '',
      instanceRef, setReady, timeRef, drawAt, reportUnavailable,
    })
  }, [assRef, className, containerRef, drawAt, fontLabel, instanceRef, reportUnavailable,
    setReady, timeRef])
}

interface SessionOptions extends Omit<InstanceOptions, 'containerRef' | 'assRef'> {
  container: HTMLElement
  ass: string
}

/** 建 canvas、起实例，返回 cleanup：先摘 canvas 再 destroy，容器和 React 都不受影响。 */
function runJassubSession(options: SessionOptions): () => void {
  const { container, className, fontLabel, ass } = options
  const canvas = mountCanvas(container, className)
  let disposed = false
  let instance: JassubLike | null = null
  void startJassub(canvas, fontLabel, ass)
    .then((created) => {
      instance = created
      if (!created) return
      if (disposed) {
        void created.destroy()
        return
      }
      options.instanceRef.current = created
      options.setReady(true)
      // 实例就绪先画当前时刻，不然要等第一次时间变化才有画面
      options.drawAt(options.timeRef.current)
    })
    .catch(() => {
      if (!disposed) options.reportUnavailable()
    })
  return () => {
    disposed = true
    options.instanceRef.current = null
    options.setReady(false)
    // 先摘自己的 canvas：destroy 内部也会 remove 它，Element.remove 是幂等的；
    // 先摘保证切字体时容器里不会堆旧 canvas，React 也永远不碰这个节点。
    canvas.remove()
    if (instance) void instance.destroy()
  }
}

/** `manualRender` 是异步的：上一帧没画完就跳过这一帧，别把 wasm 的活堆起来。 */
function useDrawAt(
  instanceRef: RefObject<JassubLike | null>,
  state: LayerState,
): (timeSec: number) => void {
  const { drawingRef, lastDrawRef } = state
  return useCallback((time: number) => {
    const instance = instanceRef.current
    if (!instance || drawingRef.current) return
    drawingRef.current = true
    lastDrawRef.current = time
    const data = {
      mediaTime: time,
      width: RENDER_WIDTH,
      height: RENDER_HEIGHT,
      expectedDisplayTime: performance.now(),
    }
    // 纯 canvas 模式下第一次 manualRender 只按新尺寸 resize、不画；再请求一次才真正出帧。
    void (async () => {
      try {
        await instance.manualRender(data, true)
        await instance.manualRender(data, true)
      } catch { /* 单帧失败不拖垮预览 */ } finally {
        drawingRef.current = false
      }
    })()
  }, [drawingRef, instanceRef, lastDrawRef])
}

function useTrackSync(
  instanceRef: RefObject<JassubLike | null>,
  ready: boolean,
  ass: string | null,
  timeRef: RefObject<number>,
  drawAt: (timeSec: number) => void,
  reportUnavailable: () => void,
): void {
  useEffect(() => {
    const instance = instanceRef.current
    if (!ready || !instance || !ass) return
    let alive = true
    void instance.renderer
      .setTrack(ass)
      .then(async () => {
        // ⚠️ 换 track 会把 libass 的帧尺寸重置成 0 —— 必须重新设一次尺寸，
        // 否则整帧画成空白（实测：换完不 resize 就是 0 个不透明像素）。
        await instance.renderer._resizeCanvas(RENDER_WIDTH, RENDER_HEIGHT,
                                              RENDER_WIDTH, RENDER_HEIGHT)
        if (alive) drawAt(timeRef.current)
      })
      .catch(() => {
        if (alive) reportUnavailable()
      })
    return () => {
      alive = false
    }
  }, [ass, drawAt, instanceRef, ready, reportUnavailable, timeRef])
}

/** 暂停/拖动时时间一变就重画；播放中每帧读视频真实时间（和上一帧差不多就不折腾）。 */
function useTimeDraw(
  ready: boolean,
  timeSec: number,
  playing: boolean,
  state: LayerState,
  drawAt: (timeSec: number) => void,
): void {
  const { timeRef, liveTimeRef, lastDrawRef } = state
  useEffect(() => {
    if (!ready) return
    if (Math.abs(timeSec - lastDrawRef.current) < MIN_REDRAW_SEC) return
    drawAt(timeSec)
  }, [drawAt, lastDrawRef, ready, timeSec])
  useEffect(() => {
    if (!ready || !playing) return
    let handle = 0
    const tick = () => {
      const live = liveTimeRef.current?.()
      const time = typeof live === 'number' && Number.isFinite(live) ? live : timeRef.current
      if (Math.abs(time - lastDrawRef.current) >= MIN_REDRAW_SEC) drawAt(time)
      handle = requestAnimationFrame(tick)
    }
    handle = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(handle)
  }, [drawAt, lastDrawRef, liveTimeRef, playing, ready, timeRef])
}

function useLayerState(
  ass: string | null,
  timeSec: number,
  liveTimeSec: (() => number | null) | undefined,
  onUnavailable: (() => void) | undefined,
): LayerState {
  const assRef = useRef(ass)
  const timeRef = useRef(timeSec)
  const liveTimeRef = useRef(liveTimeSec)
  const unavailableRef = useRef(onUnavailable)
  const drawingRef = useRef(false)
  const lastDrawRef = useRef(-1)
  assRef.current = ass
  timeRef.current = timeSec
  liveTimeRef.current = liveTimeSec
  unavailableRef.current = onUnavailable
  return { assRef, timeRef, liveTimeRef, unavailableRef, drawingRef, lastDrawRef }
}

/** canvas 的增删只由这个文件负责，React 永远不碰它（React 只拥有外面的容器）。 */
function mountCanvas(container: HTMLElement, className: string | undefined): HTMLCanvasElement {
  const canvas = document.createElement('canvas')
  canvas.className = className ? `ed-ass-canvas ${className}` : 'ed-ass-canvas'
  canvas.width = RENDER_WIDTH
  canvas.height = RENDER_HEIGHT
  container.appendChild(canvas)
  return canvas
}

/** ASS 里用到的字体：基础字体 + 逐行 override 换过的字体。
 *  JASSUB 只喂一个字体文件时，换了字体的那一行会因为找不到字形整行画不出来（实测：
 *  e268 的「身材凹凸有致」逐行 override 成特黑体后预览整行消失）。预览只有 WASM 环境，
 *  拿不到系统字体，必须把用到的字体文件都交给 libass。 */
function fontsOf(ass: string, main: string): string[] {
  const labels = new Set<string>([main])
  for (const match of ass.matchAll(/^Style:\s*[^,]*,\s*([^,]+)/gm)) {
    const label = match[1].trim()
    if (label) labels.add(label)
  }
  for (const match of ass.matchAll(/\\fn([^\\}]+)/g)) {
    const label = match[1].trim()
    if (label) labels.add(label)
  }
  return [...labels]
}

/** 起 JASSUB 并定好帧尺寸；wasm 起不来/超时返回 null，调用方退回 DOM 预览。 */
async function startJassub(
  canvas: HTMLCanvasElement,
  fontLabel: string,
  ass: string,
): Promise<JassubLike | null> {
  const Jassub = await loadJassub()
  const labels = fontsOf(ass, fontLabel)
  const instance = new (Jassub as unknown as JassubCtor)({
    canvas,
    subContent: ass,
    fonts: labels.map((label) => fontFileUrl(label)),
    defaultFont: fontLabel,
    // 不查本机字体：会弹"读取本机字体"的权限框，安装包里也不该依赖它
    queryFonts: false,
    ...JASSUB_ASSETS,
  })
  // worker/wasm 加载失败时 `ready` 可能既不 resolve 也不 reject（比如 wasm 请求被拦），
  // 所以加个超时兜底：超时就当不可用，让调用方退回 DOM 预览。
  if (!(await _withTimeout(instance.ready, READY_TIMEOUT_MS))) {
    void instance.destroy()
    return null
  }
  // ⚠️ 纯画布模式的两个坑（都实测踩过）：
  // 1) JASSUB 自己的 ResizeObserver 靠视频宽高算尺寸，没有视频时算出 0×0，
  //    会把我们设好的尺寸再覆盖成空白 —— 先把它关掉；
  // 2) 尺寸要自己定：libass 的帧尺寸是 0 的话，整帧画成空白。
  const resizeObserver = (instance as unknown as { _ro?: ResizeObserver })._ro
  resizeObserver?.disconnect()
  await instance.renderer._resizeCanvas(RENDER_WIDTH, RENDER_HEIGHT,
                                        RENDER_WIDTH, RENDER_HEIGHT)
  return instance
}

async function _withTimeout(promise: Promise<unknown>, ms: number): Promise<boolean> {
  let timer = 0
  const timeout = new Promise<false>((resolve) => {
    timer = window.setTimeout(() => resolve(false), ms)
  })
  const done = promise.then(() => true as const)
  const result = await Promise.race([done, timeout])
  window.clearTimeout(timer)
  return result
}
