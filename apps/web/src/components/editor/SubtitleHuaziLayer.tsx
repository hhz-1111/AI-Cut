/**
 * 成片预览里的花字层。
 *
 * 两种画法：
 *  · 静态花字：一行一张整画布透明 PNG，按帧区间显示；
 *  · 带动画的花字：入场动画段是逐字烘焙好的帧序列（按时间取帧），播完用定格帧。
 *
 * Phase 3 起，动画花字在 flag `gpuEffects` 打开且后端给了 GL 材料时改走 WebGL2
 * （`huaziGlRenderer`：字图纹理 × 每帧变换），实时画不用等烘焙；任何一条失败就回到
 * 本文件的 2D 通道（一行只走一边，不混用）。静态花字永远走 2D，不受影响。
 * 默认是 auto（有 WebGL2 就开，`flags.ts` 决定）：上下文创建失败/运行中丢失都只把
 * 整层切回 2D，不抛异常、不空帧。
 *
 * 帧图由后端用和出片同一份数字烘焙，所以预览看到的就是成片里那几帧。
 * 取帧/预载/画帧的公共逻辑在 `lib/animFrameLayer.ts`（整行特效层也用它）。
 */

import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import type { PreviewHuazi } from '../../api/typesHuazi'
import { drawAnimFrame, framesReady, preloadImage, urlsOf } from '../../lib/animFrameLayer'
import { useRafDraw } from '../../lib/useRafLoop'
import { HuaziGlRenderer } from '../../preview/gl/huaziGlRenderer'
import { gpuEffectsRequested } from '../../preview/gl/flags'

export interface SubtitleHuaziLayerProps {
  items: PreviewHuazi[]
  /** 时间轴上的秒数（和字幕同一个时间基准） */
  timeSec: number
  playing: boolean
  /** 播放中读视频真实时间（比 React 的 4Hz timeupdate 顺） */
  liveTimeSec?: () => number | null
  /** 工程画布尺寸；花字 PNG 就是按它栅格的 */
  canvas: { w: number; h: number }
}

/** 预览画布尺寸（9:16，和 JASSUB 一致） */
const VIEW_WIDTH = 540
const VIEW_HEIGHT = 960
const NO_GL_ITEMS: ReadonlySet<string> = new Set()

export function SubtitleHuaziLayer(props: SubtitleHuaziLayerProps) {
  const { items, timeSec, playing, liveTimeSec, canvas } = props
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const glCanvasRef = useRef<HTMLCanvasElement>(null)
  const cacheRef = useRef(new Map<string, HTMLImageElement>())
  const glRef = useRef<HuaziGlRenderer | null>(null)
  // 改字号/位置后新图还没解码：先拿上一版同位置的花字顶着，别让画面空一下（看起来像消失）
  const lastItemsRef = useRef<PreviewHuazi[]>([])
  const timeRef = useRef(timeSec)
  timeRef.current = timeSec
  // flag 一次会话内不变（默认 auto：有 WebGL2 就开）；off 时连 GL canvas 都不建、
  // 请求也不带 gl 参数。运行中上下文丢失走下面的 glDead 分支整层回 2D。
  const [glRequested] = useState(() => gpuEffectsRequested())
  const [glDead, setGlDead] = useState(false)

  const drawRef = useRef<(time: number) => void>(() => undefined)
  const pendingRedraw = useRef(false)
  const scheduleRedraw = useCallback(() => {
    if (pendingRedraw.current) return
    pendingRedraw.current = true
    window.requestAnimationFrame(() => {
      pendingRedraw.current = false
      drawRef.current(timeRef.current)
    })
  }, [])

  const draw = useCallback((time: number) => {
    const renderer = glRef.current
    const glItems = renderer ? renderer.draw(items, time) : NO_GL_ITEMS
    drawItems(canvasRef, cacheRef.current, lastItemsRef.current, items, canvas,
              time, glItems)
    lastItemsRef.current = items
  }, [canvas.h, canvas.w, items])
  drawRef.current = draw

  // 建 GL 渲染器；创建失败/上下文丢失都只让整层回退 2D，不抛异常
  useEffect(() => {
    if (!glRequested || glDead) return
    const element = glCanvasRef.current
    if (!element) return
    const renderer = HuaziGlRenderer.create(element, () => setGlDead(true))
    glRef.current = renderer
    if (!renderer) {
      setGlDead(true)
      return
    }
    return () => {
      renderer.dispose()
      glRef.current = null
    }
  }, [glRequested, glDead])

  // 每轮预览数据换了对象：按 gl.key 登记，没就绪的条目这一轮仍画 2D
  useEffect(() => {
    glRef.current?.setItems(items, scheduleRedraw)
  }, [items, glDead, glRequested, scheduleRedraw])

  useEffect(() => {
    for (const item of items) {
      // 2D 图照载：GL 失败/回退时下一帧必须有烘焙帧可画，不能空一帧
      for (const url of urlsOf(item)) preloadImage(cacheRef.current, url, scheduleRedraw)
    }
    glRef.current?.preload(timeSec, scheduleRedraw)
  }, [items, scheduleRedraw, timeSec])

  useEffect(() => {
    if (!playing) draw(timeSec)
  }, [draw, playing, timeSec])

  useRafDraw(draw, playing, liveTimeSec, timeRef)

  return (
    <>
      <canvas
        ref={canvasRef}
        className="ed-tex-canvas"
        width={VIEW_WIDTH}
        height={VIEW_HEIGHT}
        aria-hidden="true"
      />
      {glRequested && (
        <canvas
          ref={glCanvasRef}
          className="ed-tex-canvas"
          width={VIEW_WIDTH}
          height={VIEW_HEIGHT}
          style={glDead ? { display: 'none' } : undefined}
          aria-hidden="true"
        />
      )}
    </>
  )
}

function drawItems(
  canvasRef: RefObject<HTMLCanvasElement | null>,
  cache: Map<string, HTMLImageElement>,
  previousItems: PreviewHuazi[],
  items: PreviewHuazi[],
  canvas: { w: number; h: number },
  time: number,
  glItems: ReadonlySet<string>,
) {
  const element = canvasRef.current
  const context = element?.getContext('2d')
  if (!element || !context) return
  context.clearRect(0, 0, VIEW_WIDTH, VIEW_HEIGHT)
  const sx = VIEW_WIDTH / Math.max(canvas.w, 1)
  const sy = VIEW_HEIGHT / Math.max(canvas.h, 1)
  items.forEach((item) => {
    if (item.gl && glItems.has(item.gl.key)) return
    if (time < item.start_sec || time >= item.end_sec) return
    if (item.anim) {
      if (!framesReady(cache, item.anim)) return
      drawAnimFrame(context, item.anim, time, sx, sy, cache)
      return
    }
    const image = cache.get(item.image_url)
    if (image?.complete && image.naturalWidth > 0) {
      context.drawImage(image, 0, 0, item.w * sx, item.h * sy)
      return
    }
    const previous = previousItems.find(
      (old) => old.style === item.style && old.text === item.text)
    drawPrevious(context, previous, item, time, sx, sy, cache)
  })
}

/** 新一版花字图还没加载好：拿上一版同一行、同一时段的图画着，别空一帧。 */
function drawPrevious(context: CanvasRenderingContext2D, previous: PreviewHuazi | undefined,
                      next: PreviewHuazi, time: number, sx: number, sy: number,
                      cache: Map<string, HTMLImageElement>) {
  if (!previous || previous.anim) return
  if (time < previous.start_sec || time >= previous.end_sec) return
  const image = cache.get(previous.image_url)
  if (!image?.complete || image.naturalWidth <= 0) return
  context.drawImage(image, 0, 0, next.w * sx, next.h * sy)
}
