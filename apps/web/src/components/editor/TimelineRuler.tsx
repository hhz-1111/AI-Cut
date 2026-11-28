/**
 * 时间轴标尺：按缩放自动选刻度；画布铺满一屏后，片尾之后的空白时间轴继续走刻度（弱化显示）。
 * 点击/拖动由 TimelineStrip 统一处理。
 */

import { useMemo } from 'react'
import { formatDuration } from '../../lib/format'

export interface TimelineRulerProps {
  /** 真实片长：超过它的刻度弱化，并画一条「片尾」。 */
  durationFrames: number
  /** 渲染总帧数（≥ durationFrames）：刻度一路画到画布右边缘。 */
  renderFrames: number
  fps: number
  /** 每帧像素（片子那一截的换算）：刻度密度按它选。 */
  pxPerFrame: number
}

const STEP_SECONDS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 1800]
/** 两个数字之间至少留这么大，太密就换大一档。 */
const MIN_LABEL_GAP_PX = 72
/** 片尾之后的刻度弱化，和片子内的刻度区分开。 */
const AFTER_FILM_OPACITY = 0.45

interface Tick {
  frame: number
  label: string
}

function ticksOf(totalFrames: number, fps: number, pxPerFrame: number): Tick[] {
  if (totalFrames <= 0 || fps <= 0 || pxPerFrame <= 0) return []
  const stepSec = STEP_SECONDS.find((sec) => sec * fps * pxPerFrame >= MIN_LABEL_GAP_PX)
    ?? STEP_SECONDS[STEP_SECONDS.length - 1]
  const stepFrames = Math.max(1, Math.round(stepSec * fps))
  const ticks: Tick[] = []
  for (let frame = 0; frame <= totalFrames; frame += stepFrames) {
    ticks.push({ frame, label: formatDuration(frame / fps) })
  }
  return ticks
}

export function TimelineRuler({
  durationFrames, renderFrames, fps, pxPerFrame,
}: TimelineRulerProps) {
  const ticks = useMemo(
    () => ticksOf(renderFrames, fps, pxPerFrame),
    [fps, pxPerFrame, renderFrames],
  )
  const filmEndPercent = renderFrames > durationFrames
    ? (durationFrames / renderFrames) * 100
    : null
  return (
    <div className="ed-tl-ruler" data-lane="ruler" role="presentation">
      {ticks.map((tick) => {
        const after = tick.frame > durationFrames
        return (
          <span
            key={tick.frame}
            className="ed-tl-tick"
            style={after
              ? { left: `${(tick.frame / renderFrames) * 100}%`, opacity: AFTER_FILM_OPACITY }
              : { left: `${(tick.frame / renderFrames) * 100}%` }}
          >
            <i className="ed-tl-tick-line" aria-hidden="true" />
            <em className="ed-tl-tick-label">{tick.label}</em>
          </span>
        )
      })}
      {filmEndPercent !== null && (
        <span className="ed-tl-tick" style={{ left: `${filmEndPercent}%` }} title="片尾">
          <i className="ed-tl-tick-line" aria-hidden="true"
            style={{ top: 0, background: 'var(--ink-3)' }} />
          <em className="ed-tl-tick-label" style={{ color: 'var(--ink-3)' }}>片尾</em>
        </span>
      )}
    </div>
  )
}
