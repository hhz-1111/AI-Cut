/**
 * 原片的单一播放源：成片预览手机和时间轴共用同一个 video，拖动时间轴就是 seek 它。
 * 另带一份「预览帧」：预览轴悬停时只动画面、不动播放头，点下去才把预览帧转正。
 *
 * 二期起时间轴和源片不再是一回事：clips 有切点时，成片帧要先查表换成源片帧再 seek；
 * 老工程没有 clips（或没真下刀）按整条连续原片走，行为一个字都不变。
 */

import { useCallback, useEffect, useRef, useState, type RefObject, type SyntheticEvent } from 'react'
import type { Clip } from '../../api/typesClips'

/** 片段表映射入参：时间轴和源片都按这个帧率把帧换成秒。 */
export interface ClipMap {
  fps: number
  /** 时间轴 base.clips 原样传；这里先合并首尾相接的相邻段。 */
  clips: Clip[]
}

/** 合并后的片段表 + 帧率；只有真下过刀才需要它。 */
export interface ClipCut {
  fps: number
  clips: Clip[]
}

/** 源片首尾相接的相邻段并成一段：跟后端 merge_clips 同口径，省掉没必要的查表跳段。 */
export function mergeClips(clips: Clip[]): Clip[] {
  const merged: Clip[] = []
  for (const clip of clips) {
    const last = merged.length > 0 ? merged[merged.length - 1] : null
    if (last && last.source_out === clip.source_in) {
      merged[merged.length - 1] = {
        ...last, timeline_end: clip.timeline_end, source_out: clip.source_out,
      }
      continue
    }
    merged.push(clip)
  }
  return merged
}

/**
 * 有 clips 就返回合并后的片段表；没有（老工程 JSON 里没 clips）才返回 null 走连续原片。
 * 只剩一条也不能退回老路径：剪过首尾的单条片段 source_in 已经不等于 in_frame 了。
 */
export function cutsOf(clipMap?: ClipMap | null): ClipCut | null {
  if (!clipMap || clipMap.fps <= 0 || clipMap.clips.length === 0) return null
  return { fps: clipMap.fps, clips: mergeClips(clipMap.clips) }
}

/** 成片帧 → 源片位置（工程帧口径）。落在片段外就贴到最近一段的边上。 */
export function sourceFrameAt(clips: Clip[], frame: number): number {
  for (const clip of clips) {
    if (frame >= clip.timeline_start && frame < clip.timeline_end) {
      return clip.source_in + (frame - clip.timeline_start)
    }
  }
  const first = clips[0]
  if (frame < first.timeline_start) return first.source_in
  return clips[clips.length - 1].source_out - 1
}

/** 源片帧 → 成片帧。播放头/字幕只存成片帧，源片跑过头就贴到最后一段末尾。 */
export function timelineFrameAt(clips: Clip[], frame: number): number {
  for (const clip of clips) {
    if (frame >= clip.source_in && frame < clip.source_out) {
      return clip.timeline_start + (frame - clip.source_in)
    }
  }
  const first = clips[0]
  if (frame < first.source_in) return first.timeline_start
  return clips[clips.length - 1].timeline_end - 1
}

/** 成片秒 → 源片秒。没切点时就是「源片起点 + 成片秒」，跟以前一模一样。 */
export function sourceSecOfTimeline(cut: ClipCut | null, startSec: number,
                                    timelineSec: number): number {
  if (!cut) return Math.max(0, startSec + timelineSec)
  return Math.max(0, sourceFrameAt(cut.clips, timelineSec * cut.fps) / cut.fps)
}

/** 源片秒 → 成片秒。没切点时只减掉 in_frame 偏移，跟以前一模一样。 */
export function timelineSecOfSource(cut: ClipCut | null, startSec: number,
                                    sourceSec: number): number {
  if (!cut) return Math.max(0, sourceSec - startSec)
  return Math.max(0, timelineFrameAt(cut.clips, sourceSec * cut.fps) / cut.fps)
}

export interface FilmPlayback {
  videoRef: RefObject<HTMLVideoElement | null>
  playing: boolean
  currentSec: number
  durationSec: number
  /** 预览轴当前帧；null = 没有预览，画面跟播放头。 */
  previewSec: number | null
  /** 画面此刻该显示的时刻：预览帧优先，否则播放头。 */
  displaySec: number
  toggle: () => void
  play: () => void
  pause: () => void
  seek: (sec: number) => void
  /** 只动画面、不动播放头；调用方负责只在暂停时用。 */
  seekPreview: (sec: number) => void
  /** 预览帧变成播放头（点预览轴确认）。 */
  commitPreview: () => void
  /** 丢掉预览帧，画面回到播放头。 */
  clearPreview: () => void
  /** 只播这一段：播到 endSec 自动停住，不继续往后播。 */
  playRange: (startSec: number, endSec: number) => void
  /** 播放中读"时间轴秒"（按 clips 查回成片帧，字幕/图层用）。 */
  liveTimelineSec: () => number | null
  events: {
    onPlay: () => void
    onPause: () => void
    onEnded: () => void
    onTimeUpdate: (event: SyntheticEvent<HTMLVideoElement>) => void
    onLoadedMetadata: (event: SyntheticEvent<HTMLVideoElement>) => void
  }
}

export function useFilmPlayback(sourceAsset: string, sourceStartSec: number,
                                timelineDurationSec: number,
                                clipMap?: ClipMap | null): FilmPlayback {
  const videoRef = useRef<HTMLVideoElement>(null)
  const [playing, setPlaying] = useState(false)
  const [currentSec, setCurrentSec] = useState(0)
  const [previewSec, setPreviewSec] = useState<number | null>(null)
  const [durationSec, setDurationSec] = useState(0)
  /** 非空时播到这里就停；选段播放用，拖时间轴/整片播放会清掉。 */
  const limitRef = useRef<number | null>(null)
  /** 预览帧同步存一份：timeupdate 是异步事件，只靠 state 会漏掉切预览那一拍。 */
  const previewRef = useRef<number | null>(null)
  /** 上次写进 React state 的时间轴秒。播放中限到 30Hz，避免 60Hz 全树渲染。 */
  const lastSetRef = useRef(0)
  /** 源片起点（秒）：成片第 0 帧对应源片的这一秒。必须是 ref，回调里读最新值。 */
  const startRef = useRef(sourceStartSec)
  startRef.current = sourceStartSec
  const lengthRef = useRef(timelineDurationSec)
  lengthRef.current = timelineDurationSec
  /** 有切点的片段表；null = 连续原片，所有换算都走老公式。 */
  const cutRef = useRef<ClipCut | null>(null)
  cutRef.current = cutsOf(clipMap)

  const clampTimelineSec = useCallback((sec: number) => {
    const total = lengthRef.current || 0
    const finite = Number.isFinite(sec) ? sec : 0
    if (total > 0) return Math.max(0, Math.min(finite, total))
    const video = videoRef.current
    const available = video?.duration
      ? Math.max(0, video.duration - startRef.current) : finite
    return Math.max(0, Math.min(finite, available))
  }, [])

  const sourceSecOf = useCallback((timelineSec: number) =>
    sourceSecOfTimeline(cutRef.current, startRef.current, timelineSec), [])

  const timelineSecOf = useCallback((sourceSec: number) =>
    timelineSecOfSource(cutRef.current, startRef.current, sourceSec), [])

  const applyPreview = useCallback((sec: number | null) => {
    previewRef.current = sec
    setPreviewSec(sec)
  }, [])

  useEffect(() => {
    lastSetRef.current = 0
    setCurrentSec(0)
    setPreviewSec(null)
    previewRef.current = null
    setDurationSec(timelineDurationSec > 0 ? timelineDurationSec : 0)
    setPlaying(false)
    limitRef.current = null
  }, [sourceAsset, sourceStartSec, timelineDurationSec])

  const clearPreview = useCallback(() => {
    if (previewRef.current === null) return
    // 预览帧作废后画面要回播放头，否则播放头在 10s、画面还停在鼠标划过的那一帧
    applyPreview(null)
    const video = videoRef.current
    if (video) video.currentTime = sourceSecOf(currentSec)
  }, [applyPreview, currentSec, sourceSecOf])

  const seek = useCallback((sec: number) => {
    const video = videoRef.current
    const target = clampTimelineSec(sec)
    limitRef.current = null
    applyPreview(null)
    if (video) video.currentTime = sourceSecOf(target)
    lastSetRef.current = target
    setCurrentSec(target)
  }, [applyPreview, clampTimelineSec, sourceSecOf])

  /** 播放请求被新的 load/seek 打断（AbortError）时稍后再试，避免"点了播放没反应"。 */
  const playWithRetry = useCallback((video: HTMLVideoElement, attempts = 3) => {
    void video.play().catch((exc: unknown) => {
      const aborted = exc instanceof DOMException && exc.name === 'AbortError'
      if (aborted && attempts > 1) {
        window.setTimeout(() => playWithRetry(video, attempts - 1), 250)
        return
      }
      setPlaying(false)
    })
  }, [])

  const toggle = useCallback(() => {
    const video = videoRef.current
    if (!video) return
    // 播放/暂停一出现预览帧就让位，免得声音从播放头开始、画面却停在预览帧
    clearPreview()
    if (video.paused) {
      limitRef.current = null
      playWithRetry(video)
    } else {
      video.pause()
    }
  }, [clearPreview, playWithRetry])

  const pause = useCallback(() => {
    clearPreview()
    videoRef.current?.pause()
    setPlaying(false)
  }, [clearPreview])

  const play = useCallback(() => {
    clearPreview()
    limitRef.current = null
    const video = videoRef.current
    if (video) playWithRetry(video)
  }, [clearPreview, playWithRetry])

  const playRange = useCallback((startSec: number, endSec: number) => {
    const video = videoRef.current
    if (!video) return
    const start = clampTimelineSec(startSec)
    const end = clampTimelineSec(endSec)
    applyPreview(null)
    limitRef.current = end
    video.currentTime = sourceSecOf(start)
    lastSetRef.current = start
    setCurrentSec(start)
    playWithRetry(video)
  }, [applyPreview, clampTimelineSec, playWithRetry, sourceSecOf])

  const seekPreview = useCallback((sec: number) => {
    const video = videoRef.current
    const target = clampTimelineSec(sec)
    // 只让画面对上预览帧；currentSec 是时间轴播放头，不能被鼠标带着走
    if (video) video.currentTime = sourceSecOf(target)
    applyPreview(target)
  }, [applyPreview, clampTimelineSec, sourceSecOf])

  const commitPreview = useCallback(() => {
    const preview = previewRef.current
    if (preview === null) return
    // 预览帧转正：播放头跟画面走，时间轴上的播放头才停在刚看的这一帧
    applyPreview(null)
    limitRef.current = null
    lastSetRef.current = preview
    setCurrentSec(preview)
  }, [applyPreview])

  /** 播放跨过切点：源片跑出本段就跳到下一段源片；false = 已经到成片末尾停住。 */
  const followCut = useCallback((video: HTMLVideoElement): boolean => {
    const cut = cutRef.current
    if (!cut) return true
    const sourceFrame = video.currentTime * cut.fps
    const inside = cut.clips.some((clip) =>
      sourceFrame >= clip.source_in && sourceFrame < clip.source_out)
    if (inside) return true
    const next = cut.clips.find((clip) => clip.source_in > sourceFrame)
    if (next) {
      video.currentTime = next.source_in / cut.fps
      return true
    }
    // 最后一段播完了：停在成片末尾，别让源片尾巴接着放
    const endSec = lengthRef.current
      || cut.clips[cut.clips.length - 1].timeline_end / cut.fps
    video.pause()
    lastSetRef.current = endSec
    setCurrentSec(endSec)
    return false
  }, [])

  /** 播放中把视频的源片位置换算成成片播放头；throttled = rAF 那条路，30Hz 就够。 */
  const syncFromVideo = useCallback((video: HTMLVideoElement, throttled: boolean) => {
    if (!followCut(video)) return
    const limit = limitRef.current
    const timeline = timelineSecOf(video.currentTime)
    if (limit !== null && timeline >= limit) {
      video.pause()
      video.currentTime = sourceSecOf(limit)
      limitRef.current = null
      lastSetRef.current = limit
      setCurrentSec(limit)
      return
    }
    // 画面/字幕层用 liveTimelineSec 逐帧走；这里只给播放头/时间码用。
    if (throttled && Math.abs(timeline - lastSetRef.current) < 1 / 30) return
    lastSetRef.current = timeline
    setCurrentSec(timeline)
  }, [followCut, sourceSecOf, timelineSecOf])

  // 播放中用 rAF 跟播放头：timeupdate 只有 ~4 次/秒，成片预览切空镜会晚半拍，
  // 那半拍里露的就是原片（用户报的"空镜起点多出原片/一跳一跳"）。每帧读一次就对齐了。
  useEffect(() => {
    if (!playing) return
    let handle = 0
    const tick = () => {
      const video = videoRef.current
      if (video && previewRef.current === null) syncFromVideo(video, true)
      handle = requestAnimationFrame(tick)
    }
    handle = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(handle)
  }, [playing, syncFromVideo])

  const displaySec = previewSec ?? currentSec
  const liveTimelineSec = useCallback(() => {
    const video = videoRef.current
    return video ? timelineSecOf(video.currentTime) : null
  }, [timelineSecOf])

  return {
    videoRef,
    playing,
    currentSec,
    durationSec,
    previewSec,
    displaySec,
    toggle,
    play,
    pause,
    seek,
    seekPreview,
    commitPreview,
    clearPreview,
    playRange,
    liveTimelineSec,
    events: {
      onPlay: () => {
        // 外部直接 play() 时也得让预览帧让位，否则 timeupdate 一直被挡住、播放头不动
        if (previewRef.current !== null) applyPreview(null)
        setPlaying(true)
      },
      onPause: () => setPlaying(false),
      onEnded: () => setPlaying(false),
      onTimeUpdate: (event) => {
        // 预览态下画面是预览帧，不能让它把播放头一起拖走
        if (previewRef.current !== null) return
        syncFromVideo(event.currentTarget, false)
      },
      onLoadedMetadata: (event) => {
        const video = event.currentTarget
        const total = video.duration || 0
        setDurationSec(timelineDurationSec > 0 ? timelineDurationSec
          : Math.max(0, total - sourceStartSec))
        // 模式 A 从源片第 in_frame 帧开始：加载完先对到成片第 0 帧，别先闪一段片头。
        if (previewRef.current === null) video.currentTime = sourceSecOf(0)
      },
    },
  }
}
