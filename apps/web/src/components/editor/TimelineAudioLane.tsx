/** 时间轴音频轨：源片人声波形，只负责画和定位；点击/拖动播放头由 TimelineStrip 统一处理。 */

import { useEffect, useRef, useState } from 'react'
import { fetchWaveform, type WaveformPeaks, type WaveformResult } from '../../api/client'

export interface TimelineAudioLaneProps {
  assetId: string
  durationFrames: number
  /** 片子那一截的像素宽：波形只画在片尾之前，不拉伸到"片尾之后的空白时间轴"。 */
  filmWidth: number
}

/** 波形的桶数跟着像素走：宽一点就多取一点，但不无限拉。 */
function binsOf(filmWidth: number): number {
  return Math.min(8000, Math.max(400, Math.round(filmWidth / 2)))
}

function drawWaveform(canvas: HTMLCanvasElement, peaks: WaveformPeaks, cssWidth: number): void {
  const dpr = window.devicePixelRatio || 1
  const height = canvas.clientHeight || 48
  canvas.width = Math.max(1, Math.round(cssWidth * dpr))
  canvas.height = Math.max(1, Math.round(height * dpr))
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, cssWidth, height)
  const mid = height / 2
  const amp = Math.max(2, height / 2 - 3)
  ctx.fillStyle = 'rgba(120, 128, 145, .75)'
  const bins = peaks.length
  for (let i = 0; i < bins; i += 1) {
    const [low, high] = peaks[i]
    const x = (i / Math.max(1, bins - 1)) * cssWidth
    const top = mid - high * amp
    const bottom = mid - low * amp
    ctx.fillRect(x, top, Math.max(1, cssWidth / bins + 0.4), Math.max(1, bottom - top))
  }
  ctx.fillStyle = 'rgba(120, 128, 145, .35)'
  ctx.fillRect(0, mid, cssWidth, 1)
}

function WaveformCanvas({ peaks, filmWidth }: { peaks: WaveformPeaks; filmWidth: number }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const canvas = ref.current
    if (canvas) drawWaveform(canvas, peaks, filmWidth)
  }, [filmWidth, peaks])
  return <canvas ref={ref} className="ed-tl-wave" aria-hidden="true" />
}

export function TimelineAudioLane(props: TimelineAudioLaneProps) {
  const { assetId, durationFrames, filmWidth } = props
  const [peaks, setPeaks] = useState<WaveformResult | null>(null)
  const [failed, setFailed] = useState(false)
  const bins = binsOf(filmWidth)

  useEffect(() => {
    if (!assetId || durationFrames <= 0) {
      setPeaks(null)
      return
    }
    let alive = true
    const timer = window.setTimeout(() => {
      fetchWaveform(assetId, bins)
        .then((result) => {
          if (!alive) return
          setPeaks(result)
          setFailed(false)
        })
        .catch(() => {
          if (alive) setFailed(true)
        })
    }, 220)
    return () => {
      alive = false
      window.clearTimeout(timer)
    }
  }, [assetId, bins, durationFrames])

  return (
    <div className="ed-tl-lane audio" data-lane="audio">
      <div style={{ position: 'absolute', top: 0, bottom: 0, left: 0, width: filmWidth }}>
        {peaks && peaks.peaks.length > 0
          ? <WaveformCanvas peaks={peaks.peaks} filmWidth={filmWidth} />
          : <span className="ed-tl-lane-empty">{failed ? '波形加载失败' : '波形生成中…'}</span>}
      </div>
      <span className="ed-tl-lane-tag">音频</span>
    </div>
  )
}
