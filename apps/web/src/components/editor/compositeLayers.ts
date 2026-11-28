/** 成片预览的播放层工具：两路 video 对时、b-roll 循环、手机高度观察。 */

import { useEffect, useState, type RefObject } from 'react'

/** 播放中只纠大漂移（每 250ms seek 会一顿一顿），暂停时精确 seek。 */
export function followLayer(video: HTMLVideoElement | null, target: number,
                            playing: boolean): void {
  if (!video) return
  // 素材文件没了/格式不支持：每帧 play() 只会一直 reject，还占主线程；
  // 这种素材在 useBrollPreview 里会被当成"没素材"回退源片画面。
  if (video.error) return
  const duration = video.duration || 0
  const safe = duration > 0 ? Math.min(Math.max(target, 0), duration) : Math.max(target, 0)
  if (!Number.isFinite(safe)) return
  if (playing) {
    // 素材比区间短时由这里循环。video 不要再开 loop：原生 loop 和手动 seek
    // 在结尾会互相打架，表现为放一会儿卡在最后一帧。
    if (video.ended) {
      video.currentTime = safe
      void video.play().catch(() => undefined)
      return
    }
    if (Math.abs(video.currentTime - safe) > 0.3) video.currentTime = safe
    if (video.paused) void video.play().catch(() => undefined)
    return
  }
  video.pause()
  if (Math.abs(video.currentTime - safe) > 0.04) video.currentTime = safe
}

/** b-roll 比段短就按自身长度循环，和渲染器行为一致。 */
export function loopSec(sec: number, duration: number): number {
  return duration > 0 ? ((sec % duration) + duration) % duration : Math.max(sec, 0)
}

/** 手机实际高度决定字幕字号/位置，CSS 换尺寸时字幕要跟着变。 */
export function usePhoneHeight(ref: RefObject<HTMLDivElement | null>): number {
  const [height, setHeight] = useState(320)
  useEffect(() => {
    const node = ref.current
    if (!node) return
    const sync = () => setHeight(node.getBoundingClientRect().height)
    sync()
    const observer = new ResizeObserver(sync)
    observer.observe(node)
    return () => observer.disconnect()
  }, [ref])
  return height
}
