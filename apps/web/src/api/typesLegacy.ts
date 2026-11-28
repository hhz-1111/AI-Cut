/** 旧工作台接口的类型（保留兼容）。新代码尽量用 types.ts 里的模块类型。 */

export interface MediaAsset {
  asset_id: string
  filename: string
  width: number
  height: number
  fps: string
  frames: number
  duration_sec: number
  has_audio: boolean
  project: string
  category: string
  category_short: string
  is_material: boolean
  content_hash?: string
  profiled?: boolean
  used_elsewhere?: boolean
}
export interface CatalogProject { id: string; teacher: string; categories: { name: string; short: string }[] }
export interface HistoryEntry { version: number; saved_at: string }
export interface ReplaceSuggestion {
  start_sec: number
  end_sec: number
  shots: number
  confidence: number
  scenes: string[]
}
export interface DetectResult {
  structure: Record<string, unknown>
  seconds: {
    replaceable: ReplaceSuggestion[]
  }
  total_shots: number
  talking_shots: number
  elapsed_sec: number
}
