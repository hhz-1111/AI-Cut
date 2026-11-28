/** 数字人成片接口。路由见 apps/server/api/routes_digital_human.py。 */

import { ApiError, readErrorText, request } from './http'

export type DigitalHumanMode = 'text' | 'audio' | 'import'
export type DigitalHumanStatus = 'draft' | 'queued' | 'generating' | 'ready' | 'failed'
export type DigitalHumanAudioStatus = 'none' | 'ready' | 'approved'
export type DigitalHumanVoiceSource = 'hifly' | 'fish'

/** 飞影列表只回 avatar/title/kind：没有封面也没有画幅，界面只能拿名字 + 占位图。 */
export interface DigitalHumanAvatar {
  avatar: string
  title: string
  kind: number | null
  /** 第一次生成成功后自动截的封面；没生成过就没有。 */
  cover_url?: string
}

export interface DigitalHumanTask {
  id: string
  title: string
  mode: DigitalHumanMode
  status: DigitalHumanStatus
  /** 排队位次；0=正在生成/没排队，>=1=前面还有几条。 */
  queue_position?: number
  avatar_id: string
  avatar_title: string
  /** 形象生成过一次后后端会带上封面；任务卡优先显示它。 */
  avatar_cover_url?: string
  voice_source: DigitalHumanVoiceSource
  hifly_voice_id: string
  hifly_voice_title: string
  fish_voice_id: string
  fish_voice_title: string
  fish_voice_state?: 'available' | 'missing' | 'removed_from_cut'
  text: string
  audio_path: string
  audio_status: DigitalHumanAudioStatus
  audio_params?: { speed?: number; volume?: number }
  hifly_task_id: string
  video_path: string
  error: string
  created_at: string
  updated_at: string
  /** 飞影回的真实时长；音频草稿阶段先只有 audio_duration_sec。草稿任务没有这两个字段。 */
  duration_sec?: number
  audio_duration_sec?: number
}

export interface CreateDigitalHumanTaskBody {
  title?: string
  mode?: DigitalHumanMode
  avatar_id?: string
  avatar_title?: string
  voice_source?: DigitalHumanVoiceSource
  hifly_voice_id?: string
  hifly_voice_title?: string
  fish_voice_id?: string
  fish_voice_title?: string
  text?: string
}

export interface DigitalHumanAudioParams {
  speed?: number
  volume?: number
}

/** Fish 音色；samples 是样本地址列表，试听用下面的 fishVoiceSampleUrl。 */
export interface FishVoice {
  id: string
  title: string
  state: string
  languages: string[]
  samples: string[]
  created_at: string
}

export interface FishVoiceList {
  synced_at: string
  voices: FishVoice[]
}

/** 飞影自己的克隆音；列表没有试听地址。 */
export interface HiflyVoice {
  voice: string
  title: string
  type: number | null
  rate: string
  volume: string
  pitch: string
}

export function listHiflyVoices(): Promise<HiflyVoice[]> {
  return request<{ items: HiflyVoice[] }>('/digital-human/hifly/voices')
    .then((data) => data.items)
}

async function upload<T>(path: string, form: FormData): Promise<T> {
  const response = await fetch(`/api${path}`, { method: 'POST', body: form })
  if (!response.ok) {
    throw new ApiError(readErrorText(await response.text(), response.status), response.status)
  }
  return (await response.json()) as T
}

export function importDigitalHumanVideo(file: File, title: string): Promise<DigitalHumanTask> {
  const form = new FormData()
  form.append('file', file)
  form.append('title', title)
  return upload<DigitalHumanTask>('/digital-human/import-video', form)
}

export function renameDigitalHumanTask(taskId: string, title: string): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>(`/digital-human/tasks/${encodeURIComponent(taskId)}`, {
    method: 'PATCH',
    body: JSON.stringify({ title }),
  })
}

export function updateDigitalHumanScript(
  taskId: string,
  body: { text: string; fish_voice_id: string; fish_voice_title: string },
): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/script`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    })
}

export function duplicateDigitalHumanTask(taskId: string): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/duplicate`, { method: 'POST' })
}

export function listDigitalHumanAvatars(): Promise<DigitalHumanAvatar[]> {
  return request<{ items: DigitalHumanAvatar[] }>('/digital-human/avatars')
    .then((data) => data.items)
}

export function listDigitalHumanTasks(): Promise<DigitalHumanTask[]> {
  return request<{ items: DigitalHumanTask[] }>('/digital-human/tasks')
    .then((data) => data.items)
}

export function getDigitalHumanTask(taskId: string): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>(`/digital-human/tasks/${encodeURIComponent(taskId)}`)
}

export function createDigitalHumanTask(
  body: CreateDigitalHumanTaskBody,
): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>('/digital-human/tasks', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function deleteDigitalHumanTask(taskId: string): Promise<void> {
  return request<{ deleted: boolean }>(`/digital-human/tasks/${encodeURIComponent(taskId)}`, {
    method: 'DELETE',
  }).then(() => undefined)
}

/** 问一次飞影生成到哪了；后端顺手把成片下载到本地。 */
export function pollDigitalHumanTask(taskId: string): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/poll`,
    { method: 'POST' },
  )
}

export function generateDigitalHumanAudio(
  taskId: string,
  params: DigitalHumanAudioParams = {},
): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/audio`,
    { method: 'POST', body: JSON.stringify(params) },
  )
}

/** 音频驱动：上传已有音频当驱动源（mp3/m4a/wav，后端量真实时长，5–120 秒）。 */
export function uploadDigitalHumanAudio(taskId: string, file: File): Promise<DigitalHumanTask> {
  const form = new FormData()
  form.append('file', file)
  return upload<DigitalHumanTask>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/audio/upload`, form)
}

export function approveDigitalHumanAudio(taskId: string): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/audio/approve`,
    { method: 'POST' },
  )
}

export function generateDigitalHumanVideo(taskId: string): Promise<DigitalHumanTask> {
  return request<DigitalHumanTask>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/generate`,
    { method: 'POST' },
  )
}

export function listFishVoices(refresh = false): Promise<FishVoiceList> {
  const suffix = refresh ? '?refresh=1' : ''
  return request<FishVoiceList>(`/digital-human/fish/voices${suffix}`)
}

/** 文件类地址：直接给 <video>/<audio> 的 src 或 <a download>，别 fetch 成 blob。 */
export function digitalHumanVideoUrl(taskId: string): string {
  return `/api/digital-human/tasks/${encodeURIComponent(taskId)}/video`
}

export function digitalHumanAudioUrl(taskId: string): string {
  return `/api/digital-human/tasks/${encodeURIComponent(taskId)}/audio`
}

export function fishVoiceSampleUrl(voiceId: string): string {
  return `/api/digital-human/fish/voices/${encodeURIComponent(voiceId)}/sample`
}

/** 只从 Cut 列表移除，不删 Fish 声音、不删本地音频。 */
export function forgetFishVoice(voiceId: string): Promise<void> {
  return request<{ forgotten: boolean }>(
    `/digital-human/fish/voices/${encodeURIComponent(voiceId)}`, { method: 'DELETE' })
    .then(() => undefined)
}
