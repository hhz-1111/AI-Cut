/**
 * 三期的音频状态：时间轴 BGM/音效轨 + 预览混音。
 *
 * 状态在这一个 hook 里，经 Provider 给时间轴/预览/音乐库三处共用；写回走时间轴全量保存
 * （音频全在 timeline.audio_tracks 里，不需要新接口）。
 *
 * 预览混音一律走 WebAudio：源片那个 <video> 的声音接进 AudioContext，和每条音轨的
 * <audio> 汇到同一个出口。**不能新增第二个 <video>**：实测双路同源 29.2fps→17.8fps。
 *
 * 静音：原声写 timeline.base.audio_muted（后端据此不混原声）；BGM/音效把该轨增益压到
 * -96dB 写进时间轴，导出天然静音。用户原本的音量记在 localStorage，取消静音能还原。
 */

import {
  createContext, useCallback, useContext, useEffect, useRef, useState,
  type ReactNode, type RefObject,
} from 'react'
import { saveTimeline } from '../../api/client'
import { audioAssetUrl, listAudioLibrary } from '../../api/clientAudio'
import type { ProjectDetail } from '../../api/types'
import type {
  AudioKind, AudioLibraryItem, AudioMuteState, AudioTrackData,
} from '../../api/typesAudio'
import { audioTracksOf, makeAudioTrack } from '../../api/typesAudio'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import type { TimelineWrites } from './subtitleAutosave'

const MUTE_DB = -96
const GAIN_KEY = 'cut.editor.audioGain'
/** 音频撤销栈只留最近 50 步。 */
const HISTORY_LIMIT = 50

/** 一步音频操作：整份 audio_tracks 快照 + 原声静音开关（都是时间轴里的状态）。 */
interface AudioSnapshot {
  tracks: AudioTrackData[]
  mutedSource: boolean
}

type GainMemory = Record<string, number>

function loadGainMemory(): GainMemory {
  try {
    return JSON.parse(window.localStorage.getItem(GAIN_KEY) ?? '{}') as GainMemory
  } catch {
    return {}
  }
}

function saveGainMemory(memory: GainMemory): void {
  window.localStorage.setItem(GAIN_KEY, JSON.stringify(memory))
}

function kindMuted(tracks: AudioTrackData[], kind: AudioKind): boolean {
  const list = tracks.filter((track) => track.kind === kind)
  return list.length > 0 && list.every((track) => track.gain_db <= MUTE_DB + 1)
}

/** 一条轨在这个时刻该多响：基础增益 × 淡入/淡出进度。 */
function gainAt(track: AudioTrackData, timeSec: number, fps: number, muted: boolean): number {
  if (muted) return 0
  const base = 10 ** (track.gain_db / 20)
  const into = timeSec - track.start_frame / fps
  const left = track.end_frame / fps - timeSec
  const fadeIn = track.fade_in_frames / fps
  const fadeOut = track.fade_out_frames / fps
  if (fadeIn > 0 && into < fadeIn) return base * Math.max(0, into / fadeIn)
  if (fadeOut > 0 && left < fadeOut) return base * Math.max(0, left / fadeOut)
  return base
}

// ============ 状态 ============

export interface AudioTracksArgs {
  project: ProjectDetail | null
  setProject: (project: ProjectDetail) => void
  writes: TimelineWrites
  fps: number
  fpsText: string
  durationFrames: number
  playheadFrame: number
  /** 当前右栏 tab：音乐库 tab 时 Ctrl+Z 归音频栈（和 EditorBody 的工具栏判定一致）。 */
  activeTab: string
}

export interface EditorAudio {
  tracks: AudioTrackData[]
  muted: AudioMuteState
  selectedId: string | null
  /** 音乐库正拖着哪类音频：拖着的时候把对应空轨临时展开成投放区。 */
  libraryDrag: AudioKind | null
  fps: number
  fpsText: string
  durationFrames: number
  playheadFrame: number
  saving: boolean
  canUndo: boolean
  canRedo: boolean
  undo: () => void
  redo: () => void
  /** 素材原始帧数（按工程帧率）：拉长片段的封顶用；查不到返回 0 = 不封顶。 */
  materialFramesOf: (assetId: string) => number
  select: (id: string | null) => void
  toggleMute: (kind: keyof AudioMuteState) => void
  beginLibraryDrag: (kind: AudioKind) => void
  endLibraryDrag: () => void
  addClip: (item: AudioLibraryItem, kind: AudioKind, startFrame: number) => void
  updateClip: (id: string, patch: Partial<AudioTrackData>) => void
  removeClip: (id: string) => void
}

export function useAudioTracks(args: AudioTracksArgs): EditorAudio {
  const {
    project, setProject, writes, fps, fpsText, durationFrames, playheadFrame, activeTab,
  } = args
  const [tracks, setTracks] = useState(() => audioTracksOf(project?.timeline ?? null))
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [libraryDrag, setLibraryDrag] = useState<AudioKind | null>(null)
  const [saving, setSaving] = useState(false)
  /** asset_id → 素材原始帧数。时间轴里只存 asset_id，封顶长度得从音乐库列表补。 */
  const [materialFrames, setMaterialFrames] = useState<Record<string, number>>({})
  const gainMemory = useRef<GainMemory>(loadGainMemory())
  const version = project?.version ?? 0

  // 版本变了（自己写完或外部重载）就以时间轴为准重读：时间轴是唯一真相源。
  useEffect(() => {
    setTracks(audioTracksOf(project?.timeline ?? null))
  }, [version, project?.id])

  // 拉长封顶要知道每条素材多长；后端没起音频库时静默跳过（退化成只卡片尾）。
  useEffect(() => {
    let alive = true
    const load = async () => {
      const [music, sfx] = await Promise.all([
        listAudioLibrary(fpsText, 'music').catch(() => null),
        listAudioLibrary(fpsText, 'sfx').catch(() => null),
      ])
      if (!alive) return
      const next: Record<string, number> = {}
      for (const item of [...(music?.items ?? []), ...(sfx?.items ?? [])]) {
        next[item.asset_id] = item.duration_frames
      }
      setMaterialFrames((current) => ({ ...current, ...next }))
    }
    void load()
    return () => { alive = false }
  }, [fpsText, project?.id])

  const persist = useCallback((next: AudioTrackData[], basePatch?: Record<string, unknown>) => {
    setTracks(next)
    setSaving(true)
    void writes.run(async () => {
      const current = writes.current()
      if (!current) return
      const timeline = {
        ...current.timeline,
        audio_tracks: next as unknown as Record<string, unknown>[],
        ...(basePatch ? { base: { ...current.timeline.base, ...basePatch } } : {}),
      }
      const { version: saved } = await saveTimeline(current.id, timeline, current.version)
      const nextProject = { ...current, timeline, version: saved }
      writes.apply(nextProject)
      setProject(nextProject)
    }).catch((exc: unknown) => {
      toast('error', describeError(exc))
    }).finally(() => setSaving(false))
  }, [setProject, writes])

  const muted: AudioMuteState = {
    source: Boolean(project?.timeline.base?.audio_muted),
    bgm: kindMuted(tracks, 'bgm'),
    sfx: kindMuted(tracks, 'sfx'),
  }

  // 音频专用的撤销/重做栈：每步快照整份 audio_tracks（+ 原声静音），深度 50
  const pastRef = useRef<AudioSnapshot[]>([])
  const futureRef = useRef<AudioSnapshot[]>([])
  const [historyState, setHistoryState] = useState({ canUndo: false, canRedo: false })
  const syncHistory = useCallback(() => {
    setHistoryState({ canUndo: pastRef.current.length > 0, canRedo: futureRef.current.length > 0 })
  }, [])
  const record = useCallback(() => {
    pastRef.current = [...pastRef.current, { tracks, mutedSource: muted.source }].slice(-HISTORY_LIMIT)
    futureRef.current = []
    syncHistory()
  }, [muted.source, syncHistory, tracks])
  const applySnapshot = useCallback((snapshot: AudioSnapshot) => {
    // 撤销掉的片段可能正被选中，顺手清掉选中态，别留一个不存在的选中
    setSelectedId((current) => (snapshot.tracks.some((track) => track.id === current) ? current : null))
    persist(snapshot.tracks, { audio_muted: snapshot.mutedSource })
  }, [persist])
  const undo = useCallback(() => {
    const previous = pastRef.current[pastRef.current.length - 1]
    if (!previous) return
    pastRef.current = pastRef.current.slice(0, -1)
    futureRef.current = [...futureRef.current, { tracks, mutedSource: muted.source }].slice(-HISTORY_LIMIT)
    syncHistory()
    applySnapshot(previous)
  }, [applySnapshot, muted.source, syncHistory, tracks])
  const redo = useCallback(() => {
    const next = futureRef.current[futureRef.current.length - 1]
    if (!next) return
    futureRef.current = futureRef.current.slice(0, -1)
    pastRef.current = [...pastRef.current, { tracks, mutedSource: muted.source }].slice(-HISTORY_LIMIT)
    syncHistory()
    applySnapshot(next)
  }, [applySnapshot, muted.source, syncHistory, tracks])

  // 键盘 Ctrl+Z：音乐库 tab / 有选中音频片段时先接管（捕获阶段压过区间/字幕的撤销）
  const historyActive = activeTab === 'music' || selectedId !== null
  const undoRef = useRef(undo)
  const redoRef = useRef(redo)
  useEffect(() => {
    undoRef.current = undo
    redoRef.current = redo
  }, [redo, undo])
  useEffect(() => {
    if (!historyActive) return
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA'
        || target.isContentEditable)) return
      if (!(event.ctrlKey || event.metaKey)) return
      const key = event.key.toLowerCase()
      const redoKey = key === 'y' || (key === 'z' && event.shiftKey)
      if (key !== 'z' && key !== 'y') return
      event.preventDefault()
      event.stopImmediatePropagation()
      if (redoKey) redoRef.current()
      else undoRef.current()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [historyActive])

  /** 老数据里比素材长的块：第一次被选中时夹到素材长度，只夹一次并提示。 */
  const clampedRef = useRef<Set<string>>(new Set())
  useEffect(() => {
    if (!selectedId) return
    const track = tracks.find((item) => item.id === selectedId)
    const material = track ? materialFrames[track.asset_id] ?? 0 : 0
    if (!track || material <= 0 || clampedRef.current.has(track.id)) return
    const maxEnd = track.start_frame + Math.max(1, material - track.trim_start_frame)
    if (track.end_frame <= maxEnd) return
    clampedRef.current.add(track.id)
    record()
    persist(tracks.map((item) => (item.id === track.id ? { ...item, end_frame: maxEnd } : item)))
    toast('info', '这条音频原来比素材长，已收短到素材长度')
  }, [materialFrames, persist, record, selectedId, tracks])

  const addClip = useCallback((item: AudioLibraryItem, kind: AudioKind, startFrame: number) => {
    const clip = makeAudioTrack(item, kind, startFrame, durationFrames)
    setMaterialFrames((current) => ({ ...current, [item.asset_id]: item.duration_frames }))
    setSelectedId(clip.id)
    record()
    persist([...tracks, clip])
  }, [durationFrames, persist, record, tracks])

  const updateClip = useCallback((id: string, patch: Partial<AudioTrackData>) => {
    if (typeof patch.gain_db === 'number' && patch.gain_db > MUTE_DB + 1) {
      gainMemory.current[id] = patch.gain_db
      saveGainMemory(gainMemory.current)
    }
    record()
    persist(tracks.map((track) => {
      if (track.id !== id) return track
      const merged = { ...track, ...patch }
      const material = materialFrames[merged.asset_id] ?? 0
      if (material <= 0) return merged
      const maxEnd = merged.start_frame + Math.max(1, material - merged.trim_start_frame)
      return merged.end_frame > maxEnd ? { ...merged, end_frame: maxEnd } : merged
    }))
  }, [materialFrames, persist, record, tracks])

  const removeClip = useCallback((id: string) => {
    setSelectedId((current) => (current === id ? null : current))
    record()
    persist(tracks.filter((track) => track.id !== id))
  }, [persist, record, tracks])

  const toggleMute = useCallback((kind: keyof AudioMuteState) => {
    record()
    if (kind === 'source') {
      persist(tracks, { audio_muted: !muted.source })
      return
    }
    const mute = !muted[kind]
    const next = tracks.map((track) => {
      if (track.kind !== kind) return track
      if (!mute) return { ...track, gain_db: gainMemory.current[track.id] ?? 0 }
      if (track.gain_db > MUTE_DB + 1) gainMemory.current[track.id] = track.gain_db
      return { ...track, gain_db: MUTE_DB }
    })
    saveGainMemory(gainMemory.current)
    persist(next)
  }, [muted, persist, record, tracks])

  return {
    tracks, muted, selectedId, libraryDrag, fps, fpsText, durationFrames, playheadFrame, saving,
    canUndo: historyState.canUndo,
    canRedo: historyState.canRedo,
    undo,
    redo,
    materialFramesOf: (assetId) => materialFrames[assetId] ?? 0,
    select: setSelectedId,
    toggleMute,
    beginLibraryDrag: (kind) => setLibraryDrag(kind),
    endLibraryDrag: () => setLibraryDrag(null),
    addClip, updateClip, removeClip,
  }
}

// ============ 预览混音 ============

interface VoiceChain {
  ctx: AudioContext
  voice: GainNode
}

/** 源片元素 → 混音链。一个 <video> 上只能建一次 MediaElementSource，
 *  所以按元素缓存（StrictMode 的效果重跑也不能建第二次）。 */
const voiceChains = new WeakMap<HTMLVideoElement, VoiceChain>()
let sharedContext: AudioContext | null = null

function voiceChainOf(video: HTMLVideoElement): VoiceChain {
  const cached = voiceChains.get(video)
  if (cached && cached.ctx.state !== 'closed') return cached
  if (!sharedContext || sharedContext.state === 'closed') sharedContext = new AudioContext()
  const ctx = sharedContext
  const voice = ctx.createGain()
  voice.gain.value = 1
  voice.connect(ctx.destination)
  ctx.createMediaElementSource(video).connect(voice)
  const chain = { ctx, voice }
  voiceChains.set(video, chain)
  return chain
}

interface TrackNode {
  el: HTMLAudioElement
  gain: GainNode
}

export interface PreviewAudioMixArgs {
  videoRef: RefObject<HTMLVideoElement | null>
  tracks: AudioTrackData[]
  muted: AudioMuteState
  fps: number
  /** 播放头（时间轴秒）；预览帧悬停不带着声音走。 */
  timeSec: number
  playing: boolean
}

export function usePreviewAudioMix(args: PreviewAudioMixArgs): void {
  const { videoRef, tracks, muted, fps, timeSec, playing } = args
  const ctxRef = useRef<AudioContext | null>(null)
  const voiceRef = useRef<GainNode | null>(null)
  const nodesRef = useRef<Map<string, TrackNode>>(new Map())

  // 建混音出口（用户第一次点播放时浏览器才允许出声，所以跟着 playing 建）。
  useEffect(() => {
    if (!playing) return
    const video = videoRef.current
    if (!video) return
    const chain = voiceChainOf(video)
    ctxRef.current = chain.ctx
    voiceRef.current = chain.voice
    void chain.ctx.resume()
  }, [playing, videoRef])

  // 离开编辑页时把试听停掉，否则 BGM 会一直响（<audio> 不挂在 DOM 上，没人替它收）。
  useEffect(() => () => {
    for (const node of nodesRef.current.values()) node.el.pause()
  }, [])

  // 音轨增删：一条轨一个 <audio>（不是 <video>，不额外解码画面）。
  useEffect(() => {
    const ctx = ctxRef.current
    if (!ctx) return
    const wanted = new Set(tracks.map((track) => track.id))
    for (const [id, node] of nodesRef.current) {
      if (wanted.has(id)) continue
      node.el.pause()
      node.gain.disconnect()
      nodesRef.current.delete(id)
    }
    for (const track of tracks) {
      if (nodesRef.current.has(track.id)) continue
      const el = new Audio(audioAssetUrl(track.asset_id))
      el.preload = 'auto'
      const gain = ctx.createGain()
      gain.gain.value = 0
      ctx.createMediaElementSource(el).connect(gain)
      gain.connect(ctx.destination)
      nodesRef.current.set(track.id, { el, gain })
    }
  }, [tracks, playing])

  // 对时：只在开始播/跳播时对齐；正常播放不反复 seek，会卡。
  useEffect(() => {
    for (const track of tracks) {
      const node = nodesRef.current.get(track.id)
      if (!node) continue
      const start = track.start_frame / fps
      const active = timeSec >= start && timeSec < track.end_frame / fps
      if (!playing || !active) {
        node.el.pause()
        continue
      }
      const target = timeSec - start + track.trim_start_frame / fps
      if (Math.abs(node.el.currentTime - target) > 0.35) node.el.currentTime = target
      if (node.el.paused) void node.el.play().catch(() => undefined)
    }
  }, [fps, playing, timeSec, tracks])

  // 音量/淡入淡出/静音：每拍重算增益，音频元素本身不调 volume。
  useEffect(() => {
    const ctx = ctxRef.current
    if (!ctx) return
    if (voiceRef.current) {
      voiceRef.current.gain.setTargetAtTime(muted.source ? 0 : 1, ctx.currentTime, 0.01)
    }
    for (const track of tracks) {
      const node = nodesRef.current.get(track.id)
      if (!node) continue
      const target = gainAt(track, timeSec, fps, muted[track.kind])
      node.gain.gain.setTargetAtTime(target, ctx.currentTime, 0.01)
    }
  }, [fps, muted, playing, timeSec, tracks])
}

// ============ Provider ============

const EditorAudioContext = createContext<EditorAudio | null>(null)

export function EditorAudioProvider(props: { audio: EditorAudio; children: ReactNode }) {
  return (
    <EditorAudioContext.Provider value={props.audio}>
      {props.children}
    </EditorAudioContext.Provider>
  )
}

export function useEditorAudio(): EditorAudio {
  const audio = useContext(EditorAudioContext)
  if (!audio) throw new Error('useEditorAudio 必须包在 EditorAudioProvider 里')
  return audio
}
