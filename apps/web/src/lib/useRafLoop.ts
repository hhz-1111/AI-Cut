/** 播放中按视频真实时间逐帧重画（React 的 4Hz timeupdate 不够顺）。 */

import { useEffect, type RefObject } from 'react'

export function useRafDraw(
  draw: (timeSec: number) => void,
  playing: boolean,
  liveTimeSec: (() => number | null) | undefined,
  timeRef: RefObject<number>,
) {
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
  }, [draw, liveTimeSec, playing, timeRef])
}
