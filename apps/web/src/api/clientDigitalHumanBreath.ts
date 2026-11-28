/** 数字人气口模块的独立 API：不碰智能换空镜。 */

import { request } from './http'

export type BreathMode = 'light' | 'normal' | 'strong'
export type BreathStatus = 'none' | 'analyzing' | 'ready' | 'applied' | 'failed'

export interface BreathCutView {
  start_sec: number
  end_sec: number
  gap_sec: number
  new_gap_sec: number
}

export interface BreathSpanView {
  start_sec: number
  end_sec: number
}

export interface BreathView {
  task_id: string
  status: BreathStatus
  mode: BreathMode
  original_sec: number
  processed_sec: number
  saved_sec: number
  cut_count: number
  applied: boolean
  original_audio_url: string
  preview_audio_url: string
  spans: BreathSpanView[]
  waveform: number[]
  processed_waveform: number[]
  cuts: BreathCutView[]
}

export function getBreath(taskId: string): Promise<BreathView> {
  return request<BreathView>(`/digital-human/tasks/${encodeURIComponent(taskId)}/breath`)
}

export function analyzeBreath(taskId: string, mode: BreathMode): Promise<BreathView> {
  return request<BreathView>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/breath/analyze`,
    { method: 'POST', body: JSON.stringify({ mode }) })
}

export function applyBreath(taskId: string, mode: BreathMode): Promise<BreathView> {
  return request<BreathView>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/breath/apply`,
    { method: 'POST', body: JSON.stringify({ mode }) })
}

export function resetBreath(taskId: string): Promise<BreathView> {
  return request<BreathView>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/breath/reset`,
    { method: 'POST' })
}
