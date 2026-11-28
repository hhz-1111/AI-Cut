/** 字幕样式：默认 spec、字段归一、预览 CSS。预览和渲染共用同一套归一化数值（契约 §3.5）。 */

import type { CSSProperties } from 'react'
import type { FontOption, SubtitleStyleSpec } from '../api/types'

export type { SubtitleStyleSpec }

/** 手机预览框的兜底高度（9:16）；实际高度由 usePhoneHeight 量真实 DOM。 */
export const PREVIEW_PHONE_HEIGHT_PX = 356
/** 字体存的是 GET /api/fonts 的 label；渲染时后端再翻成 libass 内部名。 */
export const DEFAULT_FONT_LABEL = '特黑体'
/**
 * 每个字体的「CSS font-size / 墨迹高」系数（= 1.08268 / 该字体墨迹高占 em 的比例）。
 *
 * **为什么按字体给**：libass 的 Fontsize 按字体自身度量（ascent+descent）缩放，
 * 浏览器 CSS font-size 却是 em —— 同一个数值不同字体画出来不一样高（实测整句
 * OPPO Sans 五档比思源黑体高 12%~17%）。以前全库只用特黑体一个系数，
 * 换字体预览和出片会一起跳大小。
 *
 * 数值与后端 `domain/subtitle/fonts.py` 的 `ink_ratio` 来自同一次实测
 * （2026-11-22，`.scratch/style-26/calibrate_sentence.py`，参考句
 * 「告别粗壮的大妈身材」），但两边口径不同：
 *   · 后端：ink_ratio = libass「墨迹高 / Fontsize」
 *   · 前端：本系数 = 渲染差 1.08268 / 「墨迹高 / em」（见后端 metrics.RENDERED_INK_RATIO）
 * 特黑体 = 1.1219，和旧常量 1.1357 差 1.2%（旧值把"渲染差"算小了）。
 */
const CSS_FONT_PER_INK_BY_FONT: Record<string, number> = {
  '特黑体': 1.12195,
  '思源黑体': 1.14569,
  // 老草稿里存过这个别名
  '思源黑体 Bold': 1.14569,
  'OPPO Sans L': 1.14569,
  'OPPO Sans R': 1.12195,
  'OPPO Sans M': 1.11616,
  'OPPO Sans B': 1.11044,
  'OPPO Sans H': 1.11044,
}
/** 特黑体锚点。逐字动画预览等自己算字号的地方，拿不到字体时用它兜底。 */
export const CSS_FONT_PER_INK = CSS_FONT_PER_INK_BY_FONT[DEFAULT_FONT_LABEL]

/** 这个字体的「CSS font-size / 墨迹高」系数；没登记的字体回退特黑体锚点。 */
export function cssFontPerInk(font: string | undefined): number {
  return CSS_FONT_PER_INK_BY_FONT[font ?? ''] ?? CSS_FONT_PER_INK
}
export const FALLBACK_FONTS: FontOption[] = [
  { label: '特黑体', internal: 'Source Han Sans CN Heavy', note: '默认，和剪映一致' },
]

/** 和后端一致的默认值：白字黑描边、居中偏下。 */
export const DEFAULT_SUBTITLE_STYLE: SubtitleStyleSpec = {
  font: DEFAULT_FONT_LABEL,
  size_pct: 4.375,
  bold: true,
  color: '#FFFFFF',
  outline_color: '#000000',
  outline_pct: 0.4297,
  shadow_pct: 0,
  position_x: 0.5083,
  position_y: 0.66,
  width_scale: 1.0,
  letter_spacing_pct: 0,
  line_spacing_pct: 0,
  box_enabled: false,
  box_color: '#000000',
  box_alpha: 128,
  box_radius_pct: 18,
}

/** 与后端 `_RANGES` 对齐（超出时后端渲染会报样式非法，预览先夹住）。 */
const NUMERIC_LIMITS: Record<string, [number, number]> = {
  size_pct: [0.5, 20],
  outline_pct: [0, 5],
  shadow_pct: [0, 5],
  position_x: [0, 1],
  position_y: [0, 1],
  width_scale: [0.5, 2],
  letter_spacing_pct: [-20, 50],
  line_spacing_pct: [-20, 50],
  box_radius_pct: [0, 50],
}

const COLOR_KEYS: Array<keyof SubtitleStyleSpec> = ['color', 'outline_color', 'box_color']

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function isColor(value: unknown): value is string {
  return typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value.trim())
}

function numberField(value: unknown, fallback: number, min: number, max: number): number {
  const number = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(number) ? clamp(number, min, max) : fallback
}

/** 后端/老数据可能缺字段，一律补默认值并夹到合法范围。 */
export function normalizeSubtitleStyle(raw: Partial<SubtitleStyleSpec> | null | undefined): SubtitleStyleSpec {
  const source = raw ?? {}
  const style: SubtitleStyleSpec = { ...DEFAULT_SUBTITLE_STYLE }
  if (typeof source.font === 'string' && source.font.trim()) style.font = source.font.trim()
  if (typeof source.bold === 'boolean') style.bold = source.bold
  if (typeof source.box_enabled === 'boolean') style.box_enabled = source.box_enabled
  for (const [key, [min, max]] of Object.entries(NUMERIC_LIMITS)) {
    const field = key as keyof SubtitleStyleSpec
    style[field] = numberField(source[field], style[field] as number, min, max) as never
  }
  const alpha = Number(source.box_alpha)
  if (Number.isFinite(alpha)) style.box_alpha = Math.round(clamp(alpha, 0, 255))
  // 字幕只等比例缩放，不做横向拉伸；老工程里的字宽值统一当 1。
  style.width_scale = 1
  for (const key of COLOR_KEYS) {
    if (isColor(source[key])) style[key] = source[key] as never
  }
  return style
}

export function sameSubtitleStyle(left: SubtitleStyleSpec, right: SubtitleStyleSpec): boolean {
  const a = normalizeSubtitleStyle(left)
  const b = normalizeSubtitleStyle(right)
  return (Object.keys(DEFAULT_SUBTITLE_STYLE) as Array<keyof SubtitleStyleSpec>)
    .every((key) => a[key] === b[key])
}

function colorWithAlpha(color: string, alpha: number): string {
  const hex = color.replace('#', '').padEnd(6, '0').slice(0, 6)
  const value = Number.parseInt(hex, 16)
  const red = (value >> 16) & 255
  const green = (value >> 8) & 255
  const blue = value & 255
  const alphaText = Number(clamp(alpha, 0, 1).toFixed(3))
  return `rgba(${red}, ${green}, ${blue}, ${alphaText})`
}

interface PreviewMetrics {
  /** 墨迹高（`size_pct` 的口径）：底框的圆角和内边距按它算，和出片同口径。 */
  inkPx: number
  /** CSS font-size（em）：比墨迹高一截，见 cssFontPerInk（按字体取）。 */
  fontPx: number
  outlinePx: number
  shadowPx: number
  letterPx: number
}

/** 所有尺寸都从预览框高度按百分比换算，预览和出片才是同一套比例。 */
function previewMetrics(style: SubtitleStyleSpec, frameHeightPx: number): PreviewMetrics {
  const height = Math.max(frameHeightPx, 1)
  const inkPx = (style.size_pct / 100) * height
  return {
    inkPx,
    fontPx: inkPx * cssFontPerInk(style.font),
    outlinePx: (style.outline_pct / 100) * height,
    shadowPx: (style.shadow_pct / 100) * height,
    letterPx: (style.letter_spacing_pct / 100) * height,
  }
}

/**
 * 外框样式：定位、字号、字重、字宽、字距和底框。
 * 样例只借用这里的字号换算，定位由调用方把 position_x/y 覆盖成居中。
 */
export function subtitleFrameCss(style: SubtitleStyleSpec, frameHeightPx: number): CSSProperties {
  const { inkPx, fontPx, outlinePx, letterPx } = previewMetrics(style, frameHeightPx)
  const css: CSSProperties = {
    position: 'absolute',
    left: `${style.position_x * 100}%`,
    top: `${style.position_y * 100}%`,
    transform: 'translate(-50%, -50%)',
    transformOrigin: 'center',
    fontFamily: style.font || DEFAULT_FONT_LABEL,
    fontSize: `${fontPx.toFixed(2)}px`,
    fontWeight: style.bold ? 800 : 400,
    // 给描边留出上下余量，行高本身不影响单行文字的居中
    lineHeight: 1.4,
    letterSpacing: `${letterPx.toFixed(2)}px`,
    whiteSpace: 'nowrap',
    // 单行超长时按 92% 宽度裁掉，别溢出预览框
    maxWidth: '92%',
    textAlign: 'center',
    pointerEvents: 'none',
    overflow: 'hidden',
    // overflow 的裁切边在 padding box 上：留出描边宽度，字首字尾和上下才不会被切掉
    padding: `${Math.max(outlinePx, 0.5).toFixed(2)}px`,
  }
  if (style.box_enabled) {
    // 底框做成这层的背景，天然垫在文字下面；ASS 口径 box_alpha 0 = 不透明
    css.background = colorWithAlpha(style.box_color, 1 - style.box_alpha / 255)
    css.padding = `${Math.max(inkPx * 0.12, outlinePx).toFixed(2)}px ${Math.max(inkPx * 0.3, outlinePx).toFixed(2)}px`
    // 圆角占墨迹高度：0 = 直角，18 = 之前固定 0.18 倍的观感
    css.borderRadius = `${(inkPx * style.box_radius_pct / 100).toFixed(2)}px`
  }
  return css
}

export interface PreviewTextPaint {
  fillColor: string
  strokeColor: string
  /** SVG 的 stroke 居中：×2 后填色盖住内半圈，外侧才等于出片的描边宽。 */
  strokeWidthPx: number
  shadowFilter?: string
}

/**
 * 文字的描边/填色参数（给 SVG 用）。
 * 圆角连接也是照着 libass 的描边来的 —— HTML 的 text-stroke 只有尖角，粗描边会一块块不匀。
 */
export function subtitleTextPaint(style: SubtitleStyleSpec, frameHeightPx: number): PreviewTextPaint {
  const { outlinePx, shadowPx } = previewMetrics(style, frameHeightPx)
  const paint: PreviewTextPaint = {
    fillColor: style.color,
    strokeColor: style.outline_color,
    strokeWidthPx: outlinePx * 2,
  }
  if (shadowPx > 0) {
    paint.shadowFilter = `drop-shadow(${shadowPx.toFixed(2)}px ${shadowPx.toFixed(2)}px ${(shadowPx * 1.6).toFixed(2)}px rgba(0, 0, 0, 0.55))`
  }
  return paint
}
