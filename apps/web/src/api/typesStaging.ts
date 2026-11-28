/** 上传预识别（暂存）的接口形状。
 *
 * 单独一个文件：types.ts 已经到行数上限了（AGENTS §2.2），新的往里塞不合适。
 */

export interface StagedMaterial {
  staging_id: string
  filename: string
  project: string
  /** 首帧缩略图的完整 URL（后端直接给好，前端 <img src> 就能用） */
  thumb_url: string
  /** AI 认出来的分类；没认出来是空字符串，人自己选 */
  suggested_category: string
  /** 为什么建议这个分类（给人看的证据，也用来解释"为什么空"） */
  suggest_why: string
  summary: string
  intentions: string[]
  duration_sec: number
  width: number
  height: number
  /** 后端给的质量提醒（分辨率偏低 / 太短…），只提醒不拦 */
  warnings: string[]
  /** 库里已经有同内容素材时给它的 asset_id（逐字节相同才算） */
  duplicate_of: string
}

export interface StageConfirmItem {
  staging_id: string
  category: string
}

export interface StageConfirmBody {
  project: string
  items: StageConfirmItem[]
  uploader?: string
}

export interface StageConfirmResult {
  uploaded: import('./types').MaterialItem[]
  failed: { staging_id: string; reason: string }[]
}
