/** 字幕重建接口。从 client.ts 拆出来单独放，不占它的行数（AGENTS §2.2）。 */

import { request } from './http'
import type { AnimationCatalog } from './typesAnimation'
import type { PreviewEffect } from './typesEffect'
import type { HuaziCatalog, PreviewHuazi } from './typesHuazi'

export interface RebuildSubtitlesResult {
  version: number
  subtitle_lines: number
  warnings: string[]
}

/** 识别结果的一行：只有帧范围和文字，id/样式由前端领（工程样式）。 */
export interface DetectedSubtitleLine {
  start_frame: number
  end_frame: number
  text: string
}

export interface DetectSubtitlesResult {
  lines: DetectedSubtitleLine[]
  warnings: string[]
  /** no_script = 这条片子没读到源片文案；no_lines = 这段原片没识别到字幕；空串 = 正常。 */
  reason: '' | 'no_script' | 'no_lines'
}

/** 识别某段原片的字幕（只读，不写时间轴）。start/end 是工程帧、半开区间。 */
export function detectSubtitles(
  projectId: string,
  startFrame: number,
  endFrame: number,
): Promise<DetectSubtitlesResult> {
  return request<DetectSubtitlesResult>(
    `/projects/${encodeURIComponent(projectId)}/subtitles/detect`,
    { method: 'POST', body: JSON.stringify({ start_frame: startFrame, end_frame: endFrame }) },
  )
}

/**
 * 用源片文案重建替换段字幕（去重、逐行样式、覆盖完整）。
 * 只适用于已经采纳过方案、源片文案也读到了的工程；没读文案时后端给 422。
 */
export function rebuildProjectSubtitles(
  projectId: string,
  version: number,
): Promise<RebuildSubtitlesResult> {
  return request<RebuildSubtitlesResult>(
    `/projects/${encodeURIComponent(projectId)}/subtitles/rebuild`,
    { method: 'POST', body: JSON.stringify({ version }) },
  )
}

let catalog: Promise<AnimationCatalog> | null = null

/** 字幕入场动画预设表（面板下拉 + 预览共用一份，进程内缓存）。 */
export function getSubtitleAnimations(): Promise<AnimationCatalog> {
  if (!catalog) {
    catalog = request<AnimationCatalog>('/subtitle-animations').catch((exc: unknown) => {
      catalog = null
      throw exc
    })
  }
  return catalog
}

/** 动画预设的样例预览条：多帧横排、每帧 120×120、透明底（金粉/冰雪用）。 */
//: 预览条是仓库里的静态 PNG，改了要重生成；URL 带版本号，别让浏览器用 24h 缓存里的旧图。
const ANIM_PREVIEW_VERSION = '20261113'

export function animationPreviewUrl(presetId: string): string {
  return `/api/subtitle-animations/${encodeURIComponent(presetId)}/preview.png?v=${ANIM_PREVIEW_VERSION}`
}

export interface PreviewAssBody {
  /** 和保存到时间轴里的 subtitles 同一个形状（enabled/lines/style/animation）。 */
  subtitles: Record<string, unknown>
  canvas: { w: number; h: number }
  fps: string
  /** 播放头秒数（可选）：只先烘附近的整行特效，其余行暂时留在 ASS */
  playhead_sec?: number
  /** 成片里被空镜盖住的帧范围 [start,end)：只有与它有交集的字幕才进预览 ASS。 */
  broll_ranges?: number[][]
  /** 数字人工程：字幕整轨都烧，不受 broll_ranges 限制。 */
  digital_track?: boolean
}

export interface PreviewTexture {
  texture: string
  frames: number
  start_sec: number
  end_sec: number
  x: number
  y: number
  w: number
  h: number
  /** 帧地址模板，把 {index} 换成 0..frames-1 */
  frame_url: string
}

export interface PreviewAssResult {
  ass: string
  warnings: string[]
  textures: PreviewTexture[]
  /** 花字行的整画布 PNG（栅格器不可用时为空，那几行退回 ASS 文字） */
  huazi: PreviewHuazi[]
  /** 整行特效行（金粉/冰雪）的烘焙帧序列，这些行的文字不在 ASS 里 */
  effects: PreviewEffect[]
  /** 还有整行特效在后台烘：过一会儿再拉一次 */
  effects_pending?: boolean
  /** 还有花字在后台栅格：过一会儿再拉一次（这些行暂时留在 ASS 里） */
  huazi_pending?: boolean
  /** 还有 GL 材质在后台生成：过一会儿再拉一次（这一轮先画 2D 烘焙帧） */
  gl_pending?: boolean
}

/** 按编辑器里的草稿生成 ASS 文本（只算不存，给 JASSUB 预览用）。
 *  `gl=true` 时请求带 `?gl=1`，让后端给 snow 行附 WebGL 材质材料；flag 关时 URL 不带。 */
export function getPreviewAss(body: PreviewAssBody, gl = false,
                              quality = 540): Promise<PreviewAssResult> {
  const query = new URLSearchParams({ quality: String(quality) })
  if (gl) query.set('gl', '1')
  return request<PreviewAssResult>(`/subtitles/preview.ass?${query}`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

let huaziCatalog: Promise<HuaziCatalog> | null = null

/** 花字样式表 + 这台机器能不能画（面板和预览共用一份，进程内缓存）。 */
export function getSubtitleHuaziStyles(): Promise<HuaziCatalog> {
  if (!huaziCatalog) {
    huaziCatalog = request<HuaziCatalog>('/huazi/styles').catch((exc: unknown) => {
      huaziCatalog = null
      throw exc
    })
  }
  return huaziCatalog
}
