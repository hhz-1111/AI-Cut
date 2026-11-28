/** 「重选时段」深色弹窗（v1 Slip）：空镜区间位置/长度不变，只挑素材从第几帧开始。
 *  弹窗里只持局部草稿；点「替换片段」才写回（一次撤销），取消/遮罩/Esc 零写回。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { mediaFileUrl } from '../../api/client'
import { formatFrameTimecode } from '../../lib/frameTimecode'
import { Icon } from '../ui/Icon'
import { Filmstrip } from './Filmstrip'
import { materialFramesOf } from './sourceTime'
import '../../styles/sourceRange.css'

export interface SourceRangeDialogProps {
  segmentIndex: number
  filename: string
  assetId: string
  contentHash: string
  width: number
  height: number
  /** 素材自己的帧率。 */
  srcFps: number
  /** 素材总帧数（素材原生帧）。 */
  srcFrames: number
  /** 工程帧率：把区间工程帧数换成素材帧数。 */
  projectFps: number
  /** 当前空镜区间的长度（工程帧，固定）。 */
  intervalFrames: number
  /** 当前素材入点（素材原生帧）。 */
  currentSrcIn: number
  onConfirm: (srcInFrame: number) => void
  onCancel: () => void
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

export function SourceRangeDialog(props: SourceRangeDialogProps) {
  const {
    segmentIndex, filename, assetId, contentHash, width, height, srcFps, srcFrames,
    projectFps, intervalFrames, currentSrcIn, onConfirm, onCancel,
  } = props
  const neededFrames = useMemo(
    () => materialFramesOf(intervalFrames, projectFps, srcFps),
    [intervalFrames, projectFps, srcFps],
  )
  const tooShort = srcFrames < neededFrames
  const maxIn = Math.max(0, srcFrames - neededFrames)
  const [draft, setDraft] = useState(() => clamp(currentSrcIn, 0, maxIn))
  const start = clamp(draft, 0, maxIn)
  const startSec = srcFps > 0 ? start / srcFps : 0
  const endSec = srcFps > 0 ? (start + neededFrames) / srcFps : 0
  const totalSec = srcFps > 0 ? srcFrames / srcFps : 0
  const aspect = width > 0 && height > 0 ? width / height : 9 / 16

  const videoRef = useRef<HTMLVideoElement>(null)
  const trackRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<{ x: number; start: number; width: number } | null>(null)
  const [playing, setPlaying] = useState(false)
  const [previewSec, setPreviewSec] = useState(startSec)

  useEffect(() => {
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = previous }
  }, [])

  // 起点变了就跳到新起点（拖动窗口时画面跟着走）。
  useEffect(() => {
    const video = videoRef.current
    if (!video) return
    video.currentTime = startSec
    setPreviewSec(startSec)
  }, [startSec])

  const togglePlay = useCallback(() => {
    const video = videoRef.current
    if (!video) return
    if (video.paused) {
      video.currentTime = startSec
      void video.play().catch(() => setPlaying(false))
    } else {
      video.pause()
    }
  }, [startSec])

  const onTimeUpdate = () => {
    const video = videoRef.current
    if (!video) return
    setPreviewSec(video.currentTime)
  }

  // 播放中用 rAF 读真实 currentTime：时间码和胶片条游标都跟着走，比 timeupdate 稳。
  useEffect(() => {
    if (!playing) return
    let raf = 0
    const tick = () => {
      const video = videoRef.current
      if (video) {
        let current = video.currentTime
        if (current >= endSec - 0.01) {
          video.currentTime = startSec
          current = startSec
        }
        setPreviewSec(current)
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing, startSec, endSec])

  const onWindowPointerDown = (event: React.PointerEvent<HTMLSpanElement>) => {
    const track = trackRef.current
    if (!track || tooShort) return
    event.preventDefault()
    event.stopPropagation()
    event.currentTarget.setPointerCapture(event.pointerId)
    dragRef.current = {
      x: event.clientX, start, width: Math.max(1, track.getBoundingClientRect().width),
    }
  }
  const onWindowPointerMove = (event: React.PointerEvent<HTMLSpanElement>) => {
    const drag = dragRef.current
    if (!drag) return
    const deltaFrames = ((event.clientX - drag.x) / drag.width) * srcFrames
    setDraft(clamp(Math.round(drag.start + deltaFrames), 0, maxIn))
  }
  const onWindowPointerUp = (event: React.PointerEvent<HTMLSpanElement>) => {
    dragRef.current = null
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
  }

  // 键盘：←/→ 按素材帧微调（Shift = 1 秒），空格播放，Esc 取消，Enter 确认。
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        onCancel()
        return
      }
      if (event.key === 'Enter') {
        event.preventDefault()
        event.stopPropagation()
        if (!tooShort) onConfirm(start)
        return
      }
      if (event.key === ' ') {
        event.preventDefault()
        event.stopPropagation()
        togglePlay()
        return
      }
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault()
        event.stopPropagation()
        const step = event.shiftKey ? Math.max(1, Math.round(srcFps)) : 1
        const sign = event.key === 'ArrowRight' ? 1 : -1
        setDraft((value) => clamp(value + sign * step, 0, maxIn))
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [maxIn, onCancel, onConfirm, srcFps, start, tooShort, togglePlay])

  const hint = tooShort
    ? `素材只有 ${totalSec.toFixed(2)} 秒，这段要 ${(neededFrames / srcFps).toFixed(2)} 秒；换成更长的素材`
    : ''

  return (
    <div className="ed-range-overlay" onClick={onCancel}>
      <div
        className="ed-range-dialog"
        role="dialog"
        aria-modal="true"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="ed-range-head">
          <div>
            <h3>重选时段</h3>
            <p>
              第 {segmentIndex + 1} 段 · {filename} · 这段需要 {(neededFrames / srcFps).toFixed(2)} 秒
            </p>
          </div>
          <button type="button" className="ed-range-close" onClick={onCancel} aria-label="取消">
            <Icon name="x" size={16} />
          </button>
        </header>

        <div className="ed-range-body">
          <div className="ed-range-stage">
            <video
              ref={videoRef}
              className="ed-range-video"
              src={mediaFileUrl(assetId, '540p', contentHash)}
              muted
              playsInline
              preload="auto"
              onClick={togglePlay}
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
              onTimeUpdate={onTimeUpdate}
            />
            <button type="button" className="ed-range-play" onClick={togglePlay}
              aria-label={playing ? '暂停' : '播放'}>
              <Icon name={playing ? 'pause' : 'play'} size={18} />
            </button>
          </div>

          <div className="ed-range-film-wrap">
            <div ref={trackRef} className="ed-range-film">
              <Filmstrip
                assetId={assetId}
                totalSec={totalSec}
                laneHeightPx={76}
                aspect={aspect}
              />
              <span
                className="ed-range-win"
                style={{
                  left: `${(start / Math.max(1, srcFrames)) * 100}%`,
                  width: `${(neededFrames / Math.max(1, srcFrames)) * 100}%`,
                }}
                onPointerDown={onWindowPointerDown}
                onPointerMove={onWindowPointerMove}
                onPointerUp={onWindowPointerUp}
                onPointerCancel={onWindowPointerUp}
              />
              <span
                className="ed-range-playhead"
                style={{ left: `${Math.min(100, Math.max(0, previewSec / Math.max(totalSec, 0.001)) * 100)}%` }}
              />
            </div>
          </div>

          <div className="ed-range-timecode">
            {formatFrameTimecode(Math.round(previewSec * srcFps), srcFps)}
          </div>

          {hint && (
            <div className="ed-range-hint warn">
              <Icon name="warning" size={14} />
              <span>{hint}</span>
            </div>
          )}
        </div>

        <footer className="ed-range-foot">
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={tooShort}
            onClick={() => onConfirm(start)}
          >
            替换片段
          </button>
          <button type="button" className="btn btn-sm ed-range-cancel" onClick={onCancel}>
            取消
          </button>
        </footer>
      </div>
    </div>
  )
}
