/**
 * 时间轴的 BGM / 音效两条轨：拖入、摆位置、调长度、音量、淡入淡出、轨头静音。
 * 音轨数据全在 timeline.audio_tracks 里（一条轨 = 一个片段），写回走全量保存；
 * 预览声音由 CompositePhone 的 WebAudio 混音负责，这里只管画面和手势。
 * 没内容的轨不渲染等于折叠，不占高度（否则 6 条轨会把预览挤小）。
 * 浮层只由右键片段打开：左键选中/拖动不弹，点外面/再右键/Esc 都能关。
 * 删除走 Delete 键（没有删除按钮）。
 */

import { useEffect, useRef, useState, type DragEvent, type MouseEvent, type PointerEvent } from 'react'
import { fetchAudioWaveform } from '../../api/clientAudio'
import type {
  AudioKind, AudioLibraryItem, AudioTrackData, AudioWaveform,
} from '../../api/typesAudio'
import { audioTitleOf, formatAudioSec, kindOfAudioItem } from '../../api/typesAudio'
import { useEscapeKey } from '../../hooks/useEscapeKey'
import { useEditorAudio } from './useEditorAudio'

export interface TimelineAudioTracksProps {
  fps: number
  durationFrames: number
  pxPerFrame: number
  frameAtClientX: (clientX: number) => number
}
type DragMode = 'move' | 'start' | 'end'
interface DragState {
  id: string
  mode: DragMode
  startX: number
  originStart: number
  originEnd: number
  originTrim: number
  /** 素材原始帧数；0 = 不知道，退化成只卡到片尾。 */
  material: number
}
interface ClipRange {
  start: number
  end: number
  trim: number
}
interface InspectorState {
  id: string
  x: number
  y: number
}
/** 一个片段最少留几帧，不然拖过头会变成点不着的线。 */
const MIN_CLIP_FRAMES = 2
const AUDIO_DRAG_TYPE = 'application/x-cut-audio'
/** 剪映风波形配色：上浅下深，BGM 蓝紫、音效青绿；中轴线也带色，不用纯白。 */
const WAVE_PALETTE = {
  bgm: { top: 'rgba(201,210,255,.95)', bottom: 'rgba(86,101,214,.9)', line: 'rgba(214,222,255,.38)' },
  sfx: { top: 'rgba(178,255,233,.95)', bottom: 'rgba(30,156,124,.9)', line: 'rgba(198,255,238,.38)' },
}
/** 波形密度按"每列 1~2 CSS px"取 bins（后端上限 2000），太密会糊成锯齿。 */
function waveBinsOf(widthPx: number): number {
  if (widthPx <= 0) return 0
  return clamp(Math.round((widthPx * 2) / 100) * 100, 200, 2000)
}
function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}
function rangeOf(state: DragState, clientX: number, pxPerFrame: number,
                 durationFrames: number): ClipRange {
  const delta = Math.round((clientX - state.startX) / Math.max(0.01, pxPerFrame))
  if (state.mode === 'start') {
    // 左端只能往回放到素材第 0 帧（trim 归零），片段总长不变
    const start = clamp(state.originStart + delta, state.originStart - state.originTrim,
      state.originEnd - MIN_CLIP_FRAMES)
    return { start, end: state.originEnd, trim: state.originTrim + (start - state.originStart) }
  }
  if (state.mode === 'end') {
    const minEnd = state.originStart + MIN_CLIP_FRAMES
    const raw = state.originEnd + delta
    // 往左缩不设素材上限：老数据里比素材长的块也得能先缩回来
    if (raw <= state.originEnd) {
      return { start: state.originStart, end: Math.max(raw, minEnd), trim: state.originTrim }
    }
    // 往右长：一头卡片尾，一头卡素材原始长度（不靠循环补）
    const materialEnd = state.material > 0
      ? state.originStart + (state.material - state.originTrim)
      : durationFrames
    const end = Math.min(raw, durationFrames, Math.max(minEnd, materialEnd))
    return { start: state.originStart, end, trim: state.originTrim }
  }
  const length = state.originEnd - state.originStart
  const start = clamp(state.originStart + delta, 0, Math.max(0, durationFrames - length))
  return { start, end: start + length, trim: state.originTrim }
}
/** 音量/淡入淡出滑条：拖动时只动本地，松手才写回时间轴（不然每像素一次保存）。 */
function RangeRow(props: {
  label: string
  value: number
  min: number
  max: number
  step?: number
  unit: string
  onCommit: (value: number) => void
}) {
  const [draft, setDraft] = useState(props.value)
  const draftRef = useRef(props.value)
  useEffect(() => {
    setDraft(props.value)
    draftRef.current = props.value
  }, [props.value])
  const commit = () => {
    if (draftRef.current !== props.value) props.onCommit(draftRef.current)
  }
  return (
    <label className="ed-audio-range">
      <span className="ed-audio-range-label">{props.label}</span>
      <input
        type="range"
        min={props.min}
        max={props.max}
        step={props.step ?? 1}
        value={draft}
        onChange={(event) => {
          const next = Number(event.target.value)
          draftRef.current = next
          setDraft(next)
        }}
        onPointerUp={commit}
        onKeyUp={commit}
      />
      <span className="ed-audio-range-val">{Math.round(draft * 10) / 10}{props.unit}</span>
    </label>
  )
}
function ClipInspector(props: {
  track: AudioTrackData
  anchor: { x: number; y: number }
  fps: number
  panelRef: { current: HTMLDivElement | null }
  onUpdate: (patch: Partial<AudioTrackData>) => void
}) {
  const { track, anchor, fps, onUpdate } = props
  // 靠近屏幕底部就翻到点击点上方：别让浮层盖住被点的那个片段
  const estimatedHeight = 250
  const style = {
    left: clamp(anchor.x, 8, Math.max(8, window.innerWidth - 300)),
    top: anchor.y + 14 + estimatedHeight <= window.innerHeight
      ? anchor.y + 14
      : Math.max(8, anchor.y - estimatedHeight - 10),
  }
  return (
    <div className="ed-audio-panel" ref={props.panelRef} style={style}
      onPointerDown={(event) => event.stopPropagation()}>
      <div className="ed-audio-panel-head">
        <strong>{audioTitleOf(track.asset_id)}</strong>
        <span>{formatAudioSec((track.end_frame - track.start_frame) / fps)}</span>
      </div>
      <RangeRow
        label="音量" value={Math.round(track.gain_db)} min={-30} max={12} unit="dB"
        onCommit={(value) => onUpdate({ gain_db: value })}
      />
      <RangeRow
        label="淡入" value={track.fade_in_frames / fps} min={0} max={3} step={0.1} unit="s"
        onCommit={(value) => onUpdate({ fade_in_frames: Math.round(value * fps) })}
      />
      <RangeRow
        label="淡出" value={track.fade_out_frames / fps} min={0} max={3} step={0.1} unit="s"
        onCommit={(value) => onUpdate({ fade_out_frames: Math.round(value * fps) })}
      />
      {track.kind === 'bgm' && (
        <label className="ed-audio-loop">
          <input type="checkbox" checked={track.loop}
            onChange={(event) => onUpdate({ loop: event.target.checked })} />
          短素材循环铺满
        </label>
      )}
      <div className="ed-audio-panel-foot">
        <span>Delete 删除 · Esc 关闭</span>
      </div>
    </div>
  )
}
/** 同一素材同一精度只请求一次波形；404/失败就返回 null，块里静默不画。 */
const WAVE_CACHE = new Map<string, Promise<AudioWaveform | null>>()

function useAudioWaveform(assetId: string, bins: number): AudioWaveform | null {
  const [wave, setWave] = useState<AudioWaveform | null>(null)
  useEffect(() => {
    // 第一次渲染还不知道块有多宽，等量到了再按宽度选精度请求
    if (!assetId || bins <= 0) return
    let alive = true
    setWave(null)
    const key = `${assetId}|${bins}`
    let task = WAVE_CACHE.get(key)
    if (!task) {
      task = fetchAudioWaveform(assetId, bins).catch(() => null)
      WAVE_CACHE.set(key, task)
    }
    void task.then((result) => {
      if (alive) setWave(result)
    })
    return () => { alive = false }
  }, [assetId, bins])
  return wave
}
/** 剪映风：上下对称的实心竖条（1px 柱 + 1px 缝）+ 竖向渐变 + 1px 中轴线。 */
function drawWave(canvas: HTMLCanvasElement, wave: AudioWaveform | null,
                  trimFrames: number, lengthFrames: number, fps: number, tone: AudioKind): void {
  const width = canvas.clientWidth
  const height = canvas.clientHeight
  const dpr = window.devicePixelRatio || 1
  canvas.width = Math.max(1, Math.round(width * dpr))
  canvas.height = Math.max(1, Math.round(height * dpr))
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, width, height)
  if (!wave || wave.duration_sec <= 0 || wave.peaks.length === 0 || fps <= 0) return
  const palette = WAVE_PALETTE[tone]
  const peaks = wave.peaks
  const bins = peaks.length
  const mid = height / 2
  const amp = Math.max(1, height / 2 - 1)
  const columns = Math.max(1, Math.floor(width / 2))
  const startSec = trimFrames / fps
  const secPerColumn = (lengthFrames / fps) / columns
  const fade = ctx.createLinearGradient(0, 0, 0, height)
  fade.addColorStop(0, palette.top)
  fade.addColorStop(1, palette.bottom)
  ctx.globalAlpha = 0.8
  ctx.fillStyle = fade
  for (let column = 0; column < columns; column += 1) {
    const from = clamp(Math.floor(((startSec + column * secPerColumn) / wave.duration_sec) * bins),
      0, bins - 1)
    const to = Math.max(from + 1, Math.min(bins,
      Math.floor(((startSec + (column + 1) * secPerColumn) / wave.duration_sec) * bins)))
    let low = 0
    let high = 0
    for (let index = from; index < to; index += 1) {
      low = Math.min(low, peaks[index][0])
      high = Math.max(high, peaks[index][1])
    }
    const top = mid - high * amp
    ctx.fillRect(column * 2, top, 1, Math.max(1, mid - low * amp - top))
  }
  ctx.globalAlpha = 1
  ctx.fillStyle = palette.line
  ctx.fillRect(0, Math.round(mid), width, 1)
}
/** 片段里的波形：按片段实际取的那一段（trim + 长度）画，缩放/拖动跟着重画。 */
function ClipWave(props: {
  assetId: string
  trimFrames: number
  lengthFrames: number
  fps: number
  tone: AudioKind
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [width, setWidth] = useState(0)
  const wave = useAudioWaveform(props.assetId, waveBinsOf(width))
  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    setWidth(canvas.clientWidth)
    const observer = new ResizeObserver(() => setWidth(canvas.clientWidth))
    observer.observe(canvas)
    return () => observer.disconnect()
  }, [])
  useEffect(() => {
    const canvas = canvasRef.current
    if (canvas) {
      drawWave(canvas, wave, props.trimFrames, props.lengthFrames, props.fps, props.tone)
    }
  }, [wave, props.trimFrames, props.lengthFrames, props.fps, props.tone, width])
  return <canvas ref={canvasRef} className="ed-audio-wave" aria-hidden="true" />
}
export function TimelineAudioTracks(props: TimelineAudioTracksProps) {
  const { fps, durationFrames, pxPerFrame, frameAtClientX } = props
  const audio = useEditorAudio()
  const [draft, setDraft] = useState<ClipRange & { id: string } | null>(null)
  const [inspector, setInspector] = useState<InspectorState | null>(null)
  const panelRef = useRef<HTMLDivElement>(null)

  const closeInspector = () => setInspector(null)
  useEscapeKey(Boolean(inspector), closeInspector, { ignoreEditable: true })

  // 点浮层外面任意处关掉；右键点在片段上交给 contextmenu 决定开/关，别在这儿先关
  useEffect(() => {
    if (!inspector) return
    const onPointerDown = (event: globalThis.PointerEvent) => {
      if (panelRef.current?.contains(event.target as Node)) return
      const hitClip = (event.target as HTMLElement | null)?.closest?.('.ed-audio-clip')
      if (event.button === 2 && hitClip) return
      setInspector(null)
    }
    window.addEventListener('pointerdown', onPointerDown, true)
    return () => window.removeEventListener('pointerdown', onPointerDown, true)
  }, [inspector])

  // Delete 删选中的音频片段：只在焦点不在输入框、且别处没先处理时生效
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || !audio.selectedId) return
      if (event.ctrlKey || event.metaKey || event.altKey) return
      if (event.key !== 'Delete' && event.key !== 'Backspace') return
      const target = event.target as HTMLElement | null
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA'
        || target.isContentEditable)) return
      event.preventDefault()
      event.stopImmediatePropagation()
      audio.removeClip(audio.selectedId)
      setInspector(null)
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [audio.selectedId, audio.removeClip])
  const beginDrag = (event: PointerEvent, track: AudioTrackData, mode: DragMode) => {
    // 右键留给浮层：别让时间轴把右键当成"定位播放头"
    event.stopPropagation()
    if (event.button !== 0) return
    audio.select(track.id)
    const state: DragState = {
      id: track.id,
      mode,
      startX: event.clientX,
      originStart: track.start_frame,
      originEnd: track.end_frame,
      originTrim: track.trim_start_frame,
      material: audio.materialFramesOf(track.asset_id),
    }
    let lastX = event.clientX
    const move = (moveEvent: globalThis.PointerEvent) => {
      lastX = moveEvent.clientX
      setDraft({ id: state.id, ...rangeOf(state, lastX, pxPerFrame, durationFrames) })
    }
    const end = () => {
      window.removeEventListener('pointermove', move, true)
      window.removeEventListener('pointerup', end, true)
      setDraft(null)
      const range = rangeOf(state, lastX, pxPerFrame, durationFrames)
      const unchanged = range.start === state.originStart && range.end === state.originEnd
        && range.trim === state.originTrim
      if (unchanged) return
      audio.updateClip(state.id, {
        start_frame: range.start,
        end_frame: range.end,
        trim_start_frame: range.trim,
      })
    }
    // 捕获阶段听：拖拽途中指针滑过播放头（它 pointerup 会 stopPropagation）也要能落盘
    window.addEventListener('pointermove', move, true)
    window.addEventListener('pointerup', end, true)
  }
  const openInspector = (event: MouseEvent, track: AudioTrackData) => {
    event.preventDefault()
    event.stopPropagation()
    audio.select(track.id)
    // 再右键同一条 = 关掉；换一条 = 挪过去
    setInspector((current) => (current?.id === track.id
      ? null
      : { id: track.id, x: event.clientX, y: event.clientY }))
  }
  const dropOn = (event: DragEvent) => {
    event.preventDefault()
    audio.endLibraryDrag()
    const raw = event.dataTransfer.getData(AUDIO_DRAG_TYPE)
    if (!raw) return
    const item = JSON.parse(raw) as AudioLibraryItem
    audio.addClip(item, kindOfAudioItem(item),
      clamp(frameAtClientX(event.clientX), 0, durationFrames))
  }

  const laneProps = (kind: AudioKind) => ({
    'data-lane': kind,
    onPointerDown: () => {
      audio.select(null)
      setInspector(null)
    },
    onDragOver: (event: DragEvent) => {
      event.preventDefault()
      event.dataTransfer.dropEffect = 'copy'
    },
    onDrop: dropOn,
  })

  const kindClips = (kind: AudioKind) => audio.tracks.filter((track) => track.kind === kind)
  const inspected = audio.tracks.find((track) => track.id === inspector?.id) ?? null
  const hasBgm = kindClips('bgm').length > 0 || audio.libraryDrag === 'bgm'
  const hasSfx = kindClips('sfx').length > 0 || audio.libraryDrag === 'sfx'

  const renderClips = (kind: AudioKind) => kindClips(kind).map((track) => {
    const shown = draft?.id === track.id ? draft : {
      start: track.start_frame, end: track.end_frame, trim: track.trim_start_frame,
    }
    return (
      <div
        key={track.id}
        className={[
          'ed-audio-clip', kind === 'sfx' ? 'sfx' : '',
          audio.selectedId === track.id ? 'sel' : '',
        ].filter(Boolean).join(' ')}
        style={{
          left: `${shown.start * pxPerFrame}px`,
          width: `${Math.max(1, (shown.end - shown.start) * pxPerFrame)}px`,
        }}
        onPointerDown={(event) => beginDrag(event, track, 'move')}
        onContextMenu={(event) => openInspector(event, track)}
        title={`${audioTitleOf(track.asset_id)} · ${formatAudioSec((shown.end - shown.start) / fps)}`}
      >
        <ClipWave
          assetId={track.asset_id}
          trimFrames={shown.trim}
          lengthFrames={shown.end - shown.start}
          fps={fps}
          tone={kind}
        />
        <span className="ed-audio-clip-shade" aria-hidden="true" />
        <span className="ed-audio-clip-name">{audioTitleOf(track.asset_id)}</span>
        <button type="button" className="ed-audio-edge left" aria-label="改起点"
          onPointerDown={(event) => beginDrag(event, track, 'start')} />
        <button type="button" className="ed-audio-edge right" aria-label="改终点"
          onPointerDown={(event) => beginDrag(event, track, 'end')} />
      </div>
    )
  })

  return (
    <>
      {hasBgm && (
        <div className="ed-tl-lane audio-track bgm" {...laneProps('bgm')}
          style={{ height: 'var(--tl-bgm-h)' }}>
          {audio.libraryDrag === 'bgm' && <span className="ed-tl-lane-empty">拖到这里当 BGM</span>}
          {renderClips('bgm')}
        </div>
      )}
      {hasSfx && (
        <div className="ed-tl-lane audio-track sfx" {...laneProps('sfx')}
          style={{ height: 'var(--tl-sfx-h)' }}>
          {audio.libraryDrag === 'sfx' && <span className="ed-tl-lane-empty">拖到这里当音效</span>}
          {renderClips('sfx')}
        </div>
      )}
      {inspected && inspector && (
        <ClipInspector
          track={inspected}
          anchor={inspector}
          fps={fps}
          panelRef={panelRef}
          onUpdate={(patch) => audio.updateClip(inspected.id, patch)}
        />
      )}
    </>
  )
}
