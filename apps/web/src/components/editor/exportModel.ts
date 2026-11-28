/**
 * 导出弹窗的纯逻辑：默认值、文件名校验、最近文件夹、成片复用判断、角标预览裁切。
 * 只有纯函数和 localStorage，不碰 React —— 组件只负责画。
 */

import type { CSSProperties } from 'react'
import { exportOverlayUrl } from '../../api/client'
import { parseFps } from '../../lib/format'
import { RENDER_KEY_PREFIX } from '../../lib/renderRevision'
import type {
  ExportCheckBody,
  ExportOptions,
  ExportOverlayMeta,
  ExportRenderBody,
  ExportSettings,
  ExportWarning,
  ProjectDetail,
  RenderResult,
} from '../../api/types'

/** 默认角标样式：白底横幅。角标开关默认开，用户关掉就整条片子不叠左上角角标。 */
export const DEFAULT_LOGO_KEY = 'logo_banner_white'
export const DEFAULT_SETTINGS: ExportSettings = {
  logo: true, logo_key: DEFAULT_LOGO_KEY, warning: 'tencent',
}

export const WARNING_LABELS: Record<ExportWarning, string> = {
  tencent: '腾讯警示语',
  bytedance: '字节警示语',
}

const RECENT_KEY = 'cut.export.folders'
const RECENT_MAX = 4
const NAME_MAX = 80
const ILLEGAL = /[\\/:*?"<>|\u0000-\u001f]/g
const RESERVED = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/i
const MP4 = /\.mp4$/i
const ABSOLUTE = /^([a-zA-Z]:[\\/]|\\\\)/

/** 弹窗里正在编辑的一份导出设置。warning 允许为空（万一后端没给默认值，按钮置灰）。 */
export interface ExportDraft {
  filename: string
  folder: string
  logo: boolean
  /** 选中的 LOGO 样式（三款内置图之一）。 */
  logo_key: string
  warning: ExportWarning | ''
  /** 导出尺寸；null = 源片/工程画布（默认）。 */
  canvas: { w: number; h: number } | null
  /** 成片帧率；默认 = 工程帧率（"25"/"60"/"30000/1001"）。 */
  fps: string
}

/** 导出页可选的帧率。默认第一项 = 工程帧率，其余是固定档位。 */
export interface FpsChoice {
  key: string
  label: string
  fps: string
}

/** 工程帧率的字符串写法（后端就是 `str(Fraction)`："25" / "30000/1001"）。 */
export function defaultFpsText(project: ProjectDetail | null): string {
  const raw = project?.timeline?.fps
  return raw ? String(raw) : '30'
}

/** 帧率的界面写法：整数照写，29.97 这种保留两位。 */
function fpsLabel(raw: string | number): string {
  const value = parseFps(raw)
  return Number.isInteger(value) ? String(value) : value.toFixed(2)
}

/**
 * 导出帧率下拉：第一项是工程帧率（默认），再补 25/30/60 里和它不同的档位。
 * 只改输出端帧率，时间轴/字幕/特效不重算。
 */
export function fpsChoices(projectFps: string | number | null | undefined): FpsChoice[] {
  const project = projectFps ? String(projectFps) : '30'
  const choices: FpsChoice[] = [
    { key: 'project', label: `工程帧率（${fpsLabel(project)}）`, fps: project },
  ]
  for (const fixed of ['25', '30', '60']) {
    if (Math.abs(parseFps(fixed) - parseFps(project)) < 1e-6) continue
    choices.push({ key: fixed, label: `${fixed} fps`, fps: fixed })
  }
  return choices
}

/** 导出页可选的尺寸。source 排第一，默认选它（定案 #7）。 */
export interface CanvasChoice {
  key: string
  label: string
  canvas: { w: number; h: number } | null
}

/** 源片尺寸 + 同方向的 1080/720 两档；横屏工程给横屏预设，竖屏给竖屏。 */
export function canvasChoices(source: { w: number; h: number } | null | undefined): CanvasChoice[] {
  const size = source && source.w > 0 && source.h > 0 ? source : { w: 1080, h: 1920 }
  const portrait = size.h >= size.w
  const hd = portrait ? { w: 1080, h: 1920 } : { w: 1920, h: 1080 }
  const sd = portrait ? { w: 720, h: 1280 } : { w: 1280, h: 720 }
  const choices: CanvasChoice[] = [
    { key: 'source', label: `源片尺寸（${size.w}×${size.h}）`, canvas: null },
  ]
  if (hd.w !== size.w || hd.h !== size.h) {
    choices.push({ key: '1080', label: `1080（${hd.w}×${hd.h}）`, canvas: hd })
  }
  if ((sd.w !== size.w || sd.h !== size.h)
    && !(sd.w === hd.w && sd.h === hd.h)) {
    choices.push({ key: '720', label: `720（${sd.w}×${sd.h}）`, canvas: sd })
  }
  return choices
}

export function canvasLabel(canvas: { w: number; h: number } | null): string {
  return canvas ? `${canvas.w}×${canvas.h}` : '源片尺寸'
}

export function isWarning(value: unknown): value is ExportWarning {
  return value === 'tencent' || value === 'bytedance'
}

/** 去掉非法字符、结尾的点和空格、重复的 .mp4，截 80 字。整串都非法时返回 ''。 */
export function sanitizeFilename(raw: string): string {
  const base = String(raw ?? '').trim().replace(MP4, '').replace(ILLEGAL, '_')
  const cleaned = base.replace(/[. ]+$/, '').slice(0, NAME_MAX)
  return RESERVED.test(cleaned) ? `${cleaned}_` : cleaned
}

/** 文件名错误提示；'' 表示没问题。 */
export function filenameError(raw: string): string {
  if (!sanitizeFilename(raw)) return '文件名不能为空（非法字符会自动换成下划线）'
  return ''
}

export function withMp4(name: string): string {
  return `${sanitizeFilename(name) || '成片'}.mp4`
}

/** 保存文件夹必须是完整路径（Windows 盘符或 UNC）；'' 表示没问题。 */
export function folderError(folder: string): string {
  const text = String(folder ?? '').trim()
  if (!text) return '要填一个保存文件夹'
  return ABSOLUTE.test(text) ? '' : '要填完整路径，比如 D:\\成片'
}

/** 路径只显示最后一级目录名，完整路径另外用小字给。 */
export function folderLabel(folder: string): string {
  const parts = String(folder ?? '').replace(/[\\/]+$/, '').split(/[\\/]/)
  return parts[parts.length - 1] || folder
}

export function recentFolders(): string[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === 'string') : []
  } catch {
    return []
  }
}

export function rememberFolder(folder: string): void {
  const text = String(folder ?? '').trim()
  if (!text) return
  try {
    const next = [text, ...recentFolders().filter((item) => item !== text)].slice(0, RECENT_MAX)
    localStorage.setItem(RECENT_KEY, JSON.stringify(next))
  } catch {
    // 隐私模式下写不了就算了，下次少一条"最近"而已
  }
}

/** 设置一致才复用旧成片：角标 + 警示语 + 画布尺寸 + 成片帧率。 */
export function sameSettings(left: ExportSettings, right: ExportSettings): boolean {
  if (left.logo !== right.logo || left.warning !== right.warning) return false
  if ((left.logo_key || 'logo') !== (right.logo_key || 'logo')) return false
  if (!sameFps(left.fps, right.fps)) return false
  const lc = left.canvas
  const rc = right.canvas
  if (!lc || !rc) return true // 老设置没记画布：不因为历史数据逼用户重渲
  return lc.w === rc.w && lc.h === rc.h
}

/** 帧率写法不同但实际一样（"29.97" == "30000/1001"）；一边没记 = 老设置，放行。 */
function sameFps(left?: string, right?: string): boolean {
  if (!left || !right) return true
  try {
    return Math.abs(parseFps(left) - parseFps(right)) < 1e-6
  } catch {
    return left === right
  }
}

/** 工程上次出片用的角标/尺寸/帧率设置；没有或者写坏了用默认（预览按钮要靠它）。 */
export function savedSettingsOf(project: ProjectDetail | null): ExportSettings {
  const raw = project?.output?.settings
  const canvas = raw?.canvas
  if (raw && typeof raw.logo === 'boolean' && isWarning(raw.warning)) {
    return {
      logo: raw.logo,
      logo_key: typeof raw.logo_key === 'string' && raw.logo_key ? raw.logo_key : 'logo',
      warning: raw.warning,
      canvas: canvas && canvas.w > 0 && canvas.h > 0 ? canvas : project?.timeline.canvas,
      fps: typeof raw.fps === 'string' ? raw.fps : defaultFpsText(project),
    }
  }
  return { ...DEFAULT_SETTINGS, canvas: project?.timeline.canvas,
           fps: defaultFpsText(project) }
}

/** 成片是不是对应当前时间轴内容：新成片比内容指纹，老成片退回版本号。
 *
 * 编辑器/自动出片所有"能不能直接复用"的判断都走这里，口径一致。
 */
export function outputSameContent(project: ProjectDetail | null): boolean {
  const output = project?.output
  if (!project || !output?.path) return false
  return output.timeline_hash && project.timeline_hash
    ? output.timeline_hash === project.timeline_hash
    : output.version === project.version
}

/** 成片能不能直接复用：内容指纹一致（老成片退回版本号）+ 角标设置也一致。
 *
 * 只看版本号的话，重新分析/套用方案会让版本 +1，哪怕时间轴内容一个字没变
 * 也会重渲一遍（用户 2026-11-06 反馈"不要老是重新出片"）。
 */
export function reusableOutput(
  project: ProjectDetail | null,
  settings: ExportSettings,
): RenderResult | null {
  const output = project?.output
  if (!project || !output?.path || !outputSameContent(project)) return null
  // 出片流水线换过版本（字幕量测/ASS/角标逻辑）：旧片子不能当新片复用，必须重渲
  if (!(output.render_key ?? '').startsWith(RENDER_KEY_PREFIX)) return null
  // 旧成片的 settings 可能是空/没有 warning（老导出/脚本直接渲染）：
  // 版本和渲染逻辑都一致时先复用，不因为一个历史空设置逼用户重新出片。
  const saved = output.settings
  const settingsKnown = Boolean(saved && typeof saved.logo === 'boolean'
    && isWarning(saved.warning))
  if (settingsKnown && !sameSettings(saved as ExportSettings, settings)) return null
  const canvas = output.canvas ?? project.timeline.canvas
  return {
    output: output.path,
    filename: output.filename || output.path.split(/[\\/]/).pop() || '成片.mp4',
    frames: output.frames ?? 0,
    canvas: { w: canvas.w, h: canvas.h },
    elapsed_sec: output.elapsed_sec ?? 0,
    size_bytes: output.size_bytes ?? 0,
    warnings: output.warnings ?? [],
    export: output.export ?? null,
    render_key: output.render_key ?? '',
    fps: output.fps || defaultFpsText(project),
  }
}

/** 弹窗初值：上次导出 > 接口默认；角标设置再兜底到工程上次出片。 */
export function draftFromOptions(
  options: ExportOptions,
  project: ProjectDetail | null,
  title: string,
): ExportDraft {
  // 老导出（warning 为空）不算数：那时还没有角标设置，不能拿它的 logo/folder 覆盖默认值
  const last = options.last && isWarning(options.last.warning) ? options.last : null
  const saved = savedSettingsOf(project)
  const fallbackName = options.default_filename || `${title || '成片'}_成片`
  const available = options.logo_options ?? [options.logo]
  const defaultLogo = available.some((item) => item.key === DEFAULT_LOGO_KEY)
    ? DEFAULT_LOGO_KEY
    : (available.find((item) => item.default_on)?.key || available[0]?.key || 'logo')
  return {
    filename: String(last?.filename || fallbackName).replace(MP4, ''),
    folder: last?.folder || options.default_folder || '',
    // 角标开关默认开（logo=true）；要关就在弹窗里现关，不沿用上次的关。
    logo: true,
    logo_key: last?.logo_key || defaultLogo,
    warning: isWarning(last?.warning) ? last.warning : saved.warning,
    // 默认源片尺寸（定案 #7）；上次选的尺寸不覆盖默认，用户要就每次显式选。
    canvas: null,
    // 帧率默认跟工程走（用户 2026-11-14 决定），不恢复上次选的 60。
    fps: defaultFpsText(project),
  }
}

/** 预览按钮用的初值：角标开关和样式都按工程上次出片设置，尺寸默认源片。 */
export function draftForPreview(
  options: ExportOptions,
  project: ProjectDetail | null,
  title: string,
): ExportDraft {
  const settings = savedSettingsOf(project)
  return {
    ...draftFromOptions(options, project, title),
    logo: settings.logo,
    logo_key: settings.logo_key || DEFAULT_LOGO_KEY,
    warning: settings.warning,
    canvas: null,
  }
}

/** 提交前的拦截原因；'' = 可以导出。 */
export function submitBlockedReason(draft: ExportDraft, problems: string[]): string {
  if (!isWarning(draft.warning)) return '请先选一个警示语'
  const nameError = filenameError(draft.filename)
  if (nameError) return nameError
  const dirError = folderError(draft.folder)
  if (dirError) return dirError
  if (problems.length > 0) return '先处理上面的问题再导出'
  return ''
}

/** 拼出片请求体；字段不合法返回 null（按钮那边已经先拦一遍）。 */
export function buildRenderBody(
  draft: ExportDraft,
  version?: number,
): ExportRenderBody | null {
  const filename = sanitizeFilename(draft.filename)
  if (!filename || !isWarning(draft.warning) || folderError(draft.folder)) return null
  return {
    filename,
    folder: draft.folder.trim(),
    logo: draft.logo,
    logo_key: draft.logo_key || 'logo',
    warning: draft.warning,
    ...(draft.canvas ? { canvas_w: draft.canvas.w, canvas_h: draft.canvas.h } : {}),
    ...(draft.fps ? { fps: draft.fps } : {}),
    ...(version !== undefined ? { version } : {}),
  }
}

/**
 * 预览成片只带"画面设置"，不带文件名/文件夹：后端 body 里 filename/folder 空着就用
 * 默认名（工程标题_成片）落到工程成片目录，行为最接近老预览。
 */
export function buildPreviewBody(
  draft: ExportDraft,
  version?: number,
): ExportRenderBody | null {
  if (!isWarning(draft.warning)) return null
  return {
    filename: '',
    folder: '',
    logo: draft.logo,
    logo_key: draft.logo_key || 'logo',
    warning: draft.warning,
    ...(draft.canvas ? { canvas_w: draft.canvas.w, canvas_h: draft.canvas.h } : {}),
    ...(draft.fps ? { fps: draft.fps } : {}),
    ...(version !== undefined ? { version } : {}),
  }
}

/** 预检请求：开关 + 画布（字幕压不压角标跟画布有关）。 */
export function buildCheckBody(draft: ExportDraft): ExportCheckBody | null {
  if (!isWarning(draft.warning)) return null
  return {
    logo: draft.logo,
    logo_key: draft.logo_key || 'logo',
    warning: draft.warning,
    ...(draft.canvas ? { canvas_w: draft.canvas.w, canvas_h: draft.canvas.h } : {}),
  }
}

export function overlayPreviewUrl(meta: ExportOverlayMeta | null | undefined): string {
  return meta?.preview_url || exportOverlayUrl(meta?.key ?? 'logo')
}

/** 接口没给 box 时用实测的内容框（见 workspace/reports/overlay_export_design.md 第一节）。 */
const MARK_BOX: Record<string, { x: number; y: number; w: number; h: number }> = {
  logo: { x: 0.0444, y: 0.0354, w: 0.2787, h: 0.0828 },
  logo_banner_red: { x: 0.0630, y: 0.7292, w: 0.3666, h: 0.0281 },
  logo_banner_white: { x: 0.0630, y: 0.7292, w: 0.3666, h: 0.0276 },
  warning_tencent: { x: 0.4009, y: 0.861, w: 0.5482, h: 0.0833 },
  warning_bytedance: { x: 0.3093, y: 0.8635, w: 0.3814, h: 0.0261 },
}

/** 接口里警示语的 key 是 tencent/bytedance，角标图 key 是 warning_*，预览框按图 key 取。 */
const MARK_KEY_ALIAS: Record<string, string> = {
  tencent: 'warning_tencent',
  bytedance: 'warning_bytedance',
}

const THUMB_WIDTH_PX = 96
const THUMB_HEIGHT_PX = 34

/**
 * 小预览要"只露角标那块"：整张 1080×1920 透明图直接缩到小框里，红字只有 2px 看不见。
 * 这里把内容框按"刚好放进缩略框、居中"算成像素坐标，图本身用绝对定位放大。
 */
export function markThumbStyle(meta: ExportOverlayMeta | null | undefined): CSSProperties {
  const key = meta ? (MARK_KEY_ALIAS[meta.key] ?? meta.key) : ''
  const box = meta?.box && meta.box.w > 0 && meta.box.h > 0
    ? meta.box
    : MARK_BOX[key]
  if (!box) return { width: '100%', left: '0', top: '0' }
  const contentW = box.w * 1080
  const contentH = box.h * 1920
  const scale = Math.min(THUMB_WIDTH_PX / contentW, THUMB_HEIGHT_PX / contentH)
  return {
    width: `${1080 * scale}px`,
    height: `${1920 * scale}px`,
    left: `${THUMB_WIDTH_PX / 2 - (box.x * 1080 + contentW / 2) * scale}px`,
    top: `${THUMB_HEIGHT_PX / 2 - (box.y * 1920 + contentH / 2) * scale}px`,
  }
}
