/**
 * 成片预览里的整行特效层（金粉飘落 / 冰雪飘动）。
 *
 * 后端把这一行（文字 + 辉光 + 粒子）烘焙成带 alpha 的帧序列：动画段逐帧取，
 * 播完换成定格图。帧图由和出片同一个烘焙器出，预览看到的就是成片那几帧。
 *
 * Phase 2 起，snow 行在 flag `gpuEffects` 打开时改走 WebGL2（`effectGlRenderer`）：
 * 用后端下发的文字层图 + 每帧材质标量重画，拖参数不用重烘；任何一行失败就回到
 * 本文件的 2D 通道（一行只走一边，不混用）。
 * 默认是 auto（有 WebGL2 就开，`flags.ts` 决定）：上下文创建失败/运行中丢失都只把
 * 整层切回 2D，不抛异常、不空帧。
 *
 * 和花字层不同，这里不能一次预载全部帧（金粉 60 帧/行，几行一起载会爆内存）：
 * 只预载播放头前后 1 秒的帧 + 定格图，换行/撤销后把旧行不用的图清掉。
 */

import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import type { PreviewEffect } from '../../api/typesEffect'
import { drawAnimFrame, framesReady, preloadImage, urlsOf } from '../../lib/animFrameLayer'
import { useRafDraw } from '../../lib/useRafLoop'
import { EffectGlRenderer, effectKeyOf } from '../../preview/gl/effectGlRenderer'
import { gpuEffectsRequested } from '../../preview/gl/flags'

export interface SubtitleEffectLayerProps {
  effects: PreviewEffect[]
  /** 时间轴上的秒数（和字幕同一个时间基准） */
  time: number
  playing: boolean
  /** 播放中读视频真实时间（比 React 的 4Hz timeupdate 顺） */
  liveTimeSec?: () => number | null
  /** 工程画布尺寸；特效坐标是画布像素 */
  canvas: { w: number; h: number }
}

/** 预览画布尺寸（9:16，和 JASSUB 一致） */
const VIEW_WIDTH = 540
const VIEW_HEIGHT = 960
const NO_GL_ROWS: ReadonlySet<string> = new Set()

export function SubtitleEffectLayer(props: SubtitleEffectLayerProps) {
  const { effects, time, playing, liveTimeSec, canvas } = props
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const glCanvasRef = useRef<HTMLCanvasElement>(null)
  const cacheRef = useRef(new Map<string, HTMLImageElement>())
  const glRef = useRef<EffectGlRenderer | null>(null)
  const timeRef = useRef(time)
  timeRef.current = time
  // flag 一次会话内不变（默认 auto：有 WebGL2 就开）；off 时连 GL canvas 都不建、
  // 请求也不带 gl 参数。运行中上下文丢失走下面的 glDead 分支整层回 2D。
  const [glRequested] = useState(() => gpuEffectsRequested())
  const [glDead, setGlDead] = useState(false)

  const drawRef = useRef<(timeSec: number) => void>(() => undefined)
  const pendingRedraw = useRef(false)
  const scheduleRedraw = useCallback(() => {
    if (pendingRedraw.current) return
    pendingRedraw.current = true
    window.requestAnimationFrame(() => {
      pendingRedraw.current = false
      drawRef.current(timeRef.current)
    })
  }, [])

  const draw = useCallback((timeSec: number) => {
    const renderer = glRef.current
    const glRows = renderer ? renderer.draw(timeSec) : NO_GL_ROWS
    drawEffects(canvasRef, cacheRef.current, effects, canvas, timeSec, glRows)
  }, [canvas.h, canvas.w, effects])
  drawRef.current = draw

  // 建 GL 渲染器；创建失败/上下文丢失都只让整层回退 2D，不抛异常
  useEffect(() => {
    if (!glRequested || glDead) return
    const element = glCanvasRef.current
    if (!element) return
    const renderer = EffectGlRenderer.create(element, () => setGlDead(true))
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

  // 每轮预览数据换了对象：按行身份登记，没就绪的行这一轮仍画 2D
  useEffect(() => {
    glRef.current?.setEffects(effects, scheduleRedraw)
  }, [effects, glDead, glRequested, scheduleRedraw])

  useEffect(() => {
    pruneCache(cacheRef.current, effects)
  }, [effects])

  // 播放头整秒跳一下再补预载：4Hz 的 time 变化里没必要每帧都算一遍窗口
  const anchorSec = Math.floor(time)
  useEffect(() => {
    // 只预载播放头附近的特效行（远处行不浪费解码）；预览动画已经采样到 ≤40 帧，
    // 附近行直接整段预载完，避免播到一半某一帧还没解码 → 那一帧特效消失（一闪一闪）
    for (const effect of effects) {
      if (!nearTime(effect, time)) continue
      for (const url of urlsOf(effect)) {
        preloadImage(cacheRef.current, url, scheduleRedraw)
      }
    }
    // GL 通道也预载同一批行（2D 图照载，GL 失败时才能下一帧无缝顶上）
    glRef.current?.preload(time, scheduleRedraw)
  }, [anchorSec, effects, scheduleRedraw])

  useEffect(() => {
    if (!playing) draw(time)
  }, [draw, playing, time])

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

function drawEffects(
  canvasRef: RefObject<HTMLCanvasElement | null>,
  cache: Map<string, HTMLImageElement>,
  effects: PreviewEffect[],
  canvas: { w: number; h: number },
  timeSec: number,
  glRows: ReadonlySet<string>,
) {
  const element = canvasRef.current
  const context = element?.getContext('2d')
  if (!element || !context) return
  context.clearRect(0, 0, VIEW_WIDTH, VIEW_HEIGHT)
  const sx = VIEW_WIDTH / Math.max(canvas.w, 1)
  const sy = VIEW_HEIGHT / Math.max(canvas.h, 1)
  for (const effect of effects) {
    if (glRows.has(effectKeyOf(effect))) continue
    if (timeSec < effect.start_sec || timeSec >= effect.end_sec) continue
    if (effect.anim) {
      // 整段帧（含定格图）没全解码就先不画：缺哪帧画上一帧会闪，顶邻近帧会跳
      if (!framesReady(cache, effect.anim)) continue
      drawAnimFrame(context, effect.anim, timeSec, sx, sy, cache)
      continue
    }
    // 没有帧序列时契约里不带裁切坐标，只能按画布铺满整屏
    drawStatic(context, effect.image_url, cache)
  }
}


function drawStatic(context: CanvasRenderingContext2D, url: string,
                    cache: Map<string, HTMLImageElement>) {
  const image = cache.get(url)
  if (!image?.complete || image.naturalWidth <= 0) return
  context.drawImage(image, 0, 0, VIEW_WIDTH, VIEW_HEIGHT)
}

/** 这条特效行在播放头附近吗（前后 3 秒），决定要不要预载它的帧。
 *  留 3 秒是为了开始播放前把整段帧解码完，播放时不再缺帧。 */
function nearTime(effect: PreviewEffect, timeSec: number): boolean {
  return timeSec >= effect.start_sec - 3 && timeSec <= effect.end_sec + 3
}

/** 换行/撤销后旧行的图没人看了：只留当前这批数据的图，别让缓存越滚越大。 */
function pruneCache(cache: Map<string, HTMLImageElement>, effects: PreviewEffect[]) {
  const keep = new Set<string>()
  for (const effect of effects) {
    for (const url of urlsOf(effect)) keep.add(url)
  }
  for (const url of cache.keys()) {
    if (!keep.has(url)) cache.delete(url)
  }
}
