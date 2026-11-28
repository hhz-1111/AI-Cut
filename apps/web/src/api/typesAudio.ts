/**
 * 三期的音频类型：音乐库列表、时间轴音轨、静音状态。
 * 字段照后端合同原样（snake_case）；时间轴音轨一份是 `AudioTrack.to_dict()` 的形状。
 * 单独成文件是因为 api/types.ts 已经贴到行数上限（AGENTS §2.2）。
 */

import type { Timeline } from './types'

export type AudioKind = 'bgm' | 'sfx'

/** GET /api/audio 的一行。tags 现在恒空，界面上别画空标签位。 */
export interface AudioLibraryItem {
  asset_id: string
  filename: string
  title: string
  category: 'music' | 'sfx'
  tags: string[]
  duration_sec: number
  duration_frames: number
  /** 后端拼好的试听地址，直接当 <audio src>。 */
  url: string
}

export interface AudioLibraryResponse {
  items: AudioLibraryItem[]
}

/** timeline.audio_tracks 的一项：一条音轨就是一个片段。 */
export interface AudioTrackData {
  id: string
  kind: AudioKind
  asset_id: string
  start_frame: number
  end_frame: number
  gain_db: number
  /** 素材比片段短时循环铺满（BGM 默认开）。 */
  loop: boolean
  fade_in_frames: number
  fade_out_frames: number
  /** 从素材第几帧开始；拖片段左边缘时改它。 */
  trim_start_frame: number
  /** 闪避参数：用户明确不要闪避，前端不暴露，回写时原样带着。 */
  ducking: Record<string, unknown>
  segments: unknown[]
}

/** 原声是成片原声开关；bgm/sfx 是整条轨静音。 */
export interface AudioMuteState {
  source: boolean
  bgm: boolean
  sfx: boolean
}

/** GET /api/audio/{asset_id}/waveform：和 media 那条同结构，peaks 是每桶的 [最小值, 最大值]。 */
export interface AudioWaveform {
  peaks: Array<[number, number]>
  bins: number
  duration_sec: number
}

export function audioTracksOf(timeline: Timeline | null): AudioTrackData[] {
  return (timeline?.audio_tracks ?? []) as unknown as AudioTrackData[]
}

/** 音乐库的一行只进 BGM 轨、音效只进音效轨：拿它自己的分类定，别跟着当前 tab 走。 */
export function kindOfAudioItem(item: AudioLibraryItem): AudioKind {
  return item.category === 'music' ? 'bgm' : 'sfx'
}

/** 片段上显示的曲名：asset_id 末段文件名去扩展名。 */
export function audioTitleOf(assetId: string): string {
  const file = assetId.split('/').filter(Boolean).pop() ?? assetId
  return file.replace(/\.[^.]+$/, '')
}

/** 时长显示：0:12 / 2:03。 */
export function formatAudioSec(sec: number): string {
  const total = Math.max(0, Math.round(sec))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

let audioSeq = 0

/** 点「+」新加一条音轨：长度以素材原始时长封顶（不靠循环补），也不越过片尾。 */
export function makeAudioTrack(
  item: AudioLibraryItem,
  kind: AudioKind,
  startFrame: number,
  totalFrames: number,
): AudioTrackData {
  audioSeq += 1
  const material = Math.max(1, Math.round(item.duration_frames))
  const start = Math.min(Math.max(0, Math.round(startFrame)), Math.max(0, totalFrames - 1))
  const end = Math.min(start + material, Math.max(start + 1, totalFrames))
  return {
    id: `au_${Date.now().toString(36)}_${audioSeq}`,
    kind,
    asset_id: item.asset_id,
    start_frame: start,
    end_frame: end,
    gain_db: 0,
    loop: kind === 'bgm',
    fade_in_frames: 0,
    fade_out_frames: 0,
    trim_start_frame: 0,
    ducking: {},
    segments: [],
  }
}
