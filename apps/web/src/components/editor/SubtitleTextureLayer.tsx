/** 成片预览里的剪映粒子贴图层：按当前时间换帧，叠在字幕上面（和剪映一致）。 */

import { useCallback, useEffect, useRef } from 'react'
import type { PreviewTexture } from '../../api/clientSubtitles'

export interface SubtitleTextureLayerProps {
  textures: PreviewTexture[]
  /** 时间轴上的秒数（和字幕同一个时间基准） */
  timeSec: number
  playing: boolean
  /** 播放中读视频真实时间（比 React 的 4Hz timeupdate 顺） */
  liveTimeSec?: () => number | null
  /** 工程画布尺寸；贴图坐标是画布像素 */
  canvas: { w: number; h: number }
}

/** 预览画布尺寸（9:16，和 JASSUB 一致；够清楚又不至于太重） */
const VIEW_WIDTH = 540
const VIEW_HEIGHT = 960

export function SubtitleTextureLayer(props: SubtitleTextureLayerProps) {
  const { textures, timeSec, playing, liveTimeSec, canvas } = props
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const cacheRef = useRef(new Map<string, HTMLImageElement>())
  const timeRef = useRef(timeSec)
  timeRef.current = timeSec

  const draw = useCallback((time: number) => {
    const element = canvasRef.current
    if (!element) return
    const context = element.getContext('2d')
    if (!context) return
    context.clearRect(0, 0, VIEW_WIDTH, VIEW_HEIGHT)
    const sx = VIEW_WIDTH / Math.max(canvas.w, 1)
    const sy = VIEW_HEIGHT / Math.max(canvas.h, 1)
    for (const item of textures) {
      if (time < item.start_sec || time >= item.end_sec) continue
      const progress = (time - item.start_sec) / Math.max(item.end_sec - item.start_sec, 0.001)
      const index = Math.min(item.frames - 1, Math.max(0, Math.floor(progress * item.frames)))
      const image = cacheRef.current.get(item.frame_url.replace('{index}', String(index)))
      if (image?.complete && image.naturalWidth > 0) {
        context.drawImage(image, item.x * sx, item.y * sy, item.w * sx, item.h * sy)
      }
    }
  }, [canvas.h, canvas.w, textures])

  // 贴图不多（金粉 213 帧、冰雪 86 帧），一次性加载进内存，播放时不再等网络
  useEffect(() => {
    for (const item of textures) {
      for (let index = 0; index < item.frames; index += 1) {
        const url = item.frame_url.replace('{index}', String(index))
        if (cacheRef.current.has(url)) continue
        const image = new Image()
        image.decoding = 'async'
        image.src = url
        cacheRef.current.set(url, image)
      }
    }
  }, [textures])

  useEffect(() => {
    if (!playing) draw(timeSec)
  }, [draw, playing, timeSec])

  // 播放中按视频真实时间逐帧换贴图
  useEffect(() => {
    if (!playing) return
    let handle = 0
    const tick = () => {
      const live = liveTimeSec?.()
      draw(typeof live === 'number' && Number.isFinite(live) ? live : timeRef.current)
      handle = requestAnimationFrame(tick)
    }
    handle = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(handle)
  }, [draw, liveTimeSec, playing])

  return (
    <canvas
      ref={canvasRef}
      className="ed-tex-canvas"
      width={VIEW_WIDTH}
      height={VIEW_HEIGHT}
      aria-hidden="true"
    />
  )
}
