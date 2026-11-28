/**
 * 预览下方 46px 播放条：上一段 / 播放暂停 / 下一段 / 时间码（可点改）/ 画质 / 全屏。
 * 全项目只在这里放播放按钮：时间轴工具条、预览手机只显示状态，不再各放一个。
 */

import { useEffect, useRef, useState } from 'react'
import { formatFrameTimecode, parseFrameTimecode } from '../../lib/frameTimecode'
import { Icon, type IconName } from '../ui/Icon'
import { PreviewQualitySelect } from './EditorSettings'

export interface PlayerBarProps {
  fps: number
  durationFrames: number
  playheadFrame: number
  playing: boolean
  onTogglePlay: () => void
  onStepSegment: (direction: -1 | 1) => void
  onSeekFrame: (frame: number) => void
}

/** 全屏要整页进：分隔条、时间轴、面板都还得能用，只放大预览手机没意义。 */
function usePageFullscreen() {
  const [full, setFull] = useState(false)
  useEffect(() => {
    const sync = () => setFull(document.fullscreenElement !== null)
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  const toggle = () => {
    if (document.fullscreenElement) {
      void document.exitFullscreen()
      return
    }
    void document.querySelector('.ed-page')?.requestFullscreen()
  }
  return { full, toggle }
}

/** 时间码点一下变输入框：回车/失焦跳转，Esc 放弃。解析规则跟时间轴同一套。 */
function Timecode(props: {
  frame: number
  fps: number
  durationFrames: number
  onSeek: (frame: number) => void
}) {
  const { frame, fps, durationFrames, onSeek } = props
  const [draft, setDraft] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (draft !== null) inputRef.current?.select()
  }, [draft])

  const commit = (text: string | null) => {
    setDraft(null)
    if (text === null) return
    const parsed = parseFrameTimecode(text, fps)
    if (parsed !== null) onSeek(Math.min(Math.max(parsed, 0), durationFrames))
  }

  if (draft !== null) {
    return (
      <input
        ref={inputRef}
        className="ed-player-tc-input"
        value={draft}
        aria-label="当前时间码，输入 HH:MM:SS:FF 回车跳转"
        onChange={(event) => setDraft(event.target.value)}
        onBlur={(event) => commit(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') commit(event.currentTarget.value)
          if (event.key === 'Escape') commit(null)
        }}
      />
    )
  }
  return (
    <button
      type="button"
      className="ed-player-tc"
      title="点一下改时间码（HH:MM:SS:FF）"
      onClick={() => setDraft(formatFrameTimecode(frame, fps))}
    >
      <b>{formatFrameTimecode(frame, fps)}</b>
      <span>/ {formatFrameTimecode(durationFrames, fps)}</span>
    </button>
  )
}

function BarButton(props: { icon: IconName; label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      className="ed-player-btn"
      title={props.label}
      aria-label={props.label}
      onClick={props.onClick}
    >
      <Icon name={props.icon} size={16} />
    </button>
  )
}

export function PlayerBar(props: PlayerBarProps) {
  const { full, toggle: toggleFull } = usePageFullscreen()
  return (
    <div className="ed-player">
      <BarButton icon="chevron-left" label="上一段" onClick={() => props.onStepSegment(-1)} />
      <button
        type="button"
        className="ed-player-play"
        title={props.playing ? '暂停（空格）' : '播放（空格）'}
        aria-label={props.playing ? '暂停' : '播放'}
        onClick={props.onTogglePlay}
      >
        <Icon name={props.playing ? 'pause' : 'play'} size={16} />
      </button>
      <BarButton icon="chevron-right" label="下一段" onClick={() => props.onStepSegment(1)} />
      <Timecode
        frame={props.playheadFrame}
        fps={props.fps}
        durationFrames={props.durationFrames}
        onSeek={props.onSeekFrame}
      />
      <PreviewQualitySelect />
      <BarButton icon="expand" label={full ? '退出全屏' : '全屏'} onClick={toggleFull} />
    </div>
  )
}
