/** 数字人 P2 排空镜接口：独立于智能换空镜。 */

import { request } from './http'

export interface BrollSegment {
  start_sec: number
  end_sec: number
  text: string
  category: string
  asset_id: string
  role: string
  /** 为什么给这句配这类画面；规则版可能没有，弹窗按"没写就不显示"处理。 */
  reason?: string
}

/** 排法：mimo = MIMO 大模型判断；rules = 规则兜底；老方案没有这个字段，按规则兜底显示。 */
export type BrollPlanner = 'mimo' | 'rules' | string

export interface BrollPlan {
  task_id: string
  status: 'none' | 'ready' | 'failed'
  project_id: string
  project_name: string
  original_sec: number
  broll_sec: number
  face_ratio: number
  broll_ratio: number
  segments: BrollSegment[]
  warnings: string[]
  planner?: BrollPlanner
}

export function getDigitalHumanBroll(taskId: string): Promise<BrollPlan> {
  return request<BrollPlan>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/broll`)
}

export function planDigitalHumanBroll(taskId: string): Promise<BrollPlan> {
  return request<BrollPlan>(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/broll/plan`,
    { method: 'POST', body: JSON.stringify({}) })
}

export function applyDigitalHumanBroll(taskId: string): Promise<{
  project_id: string
  editor_href: string
}> {
  return request(
    `/digital-human/tasks/${encodeURIComponent(taskId)}/broll/apply`,
    { method: 'POST', body: JSON.stringify({}) })
}
