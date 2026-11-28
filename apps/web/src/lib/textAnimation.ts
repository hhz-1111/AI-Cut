/**
 * 字幕入场动画：把预设关键帧算成"当前帧的样子"。
 *
 * 和后端 `domain/subtitle/animation_curve.py` **同一套数学**（三次贝塞尔 + 关键帧
 * 线性插值），所以预览和出片的动作是一个意思。两边各写一遍是有意的：
 * 前端要能任意帧 seek（等不了服务端），但算法必须逐行对齐，改一边记得改另一边。
 *
 * 单位约定（跟后端一样）：
 *   - `at` / 进度：0~1，占这次动画时长的比例
 *   - scale：倍数，1 = 原大
 *   - move_x / move_y：字高倍数，正 = 右 / 下
 *   - clip：0~1，擦除进度
 */

import type { SubtitleStyleSpec } from '../api/types'
import {
  ANIMATION_NONE,
  type AnimationCatalog,
  type AnimationPolicy,
  type AnimationPreset,
  type AnimationTrackKey,
  type TextAnimationSpec,
} from '../api/typesAnimation'

export interface AnimationState {
  opacity: number
  scale: number
  /** 相对最终位置的水平位移（字高倍数） */
  moveX: number
  /** 相对最终位置的垂直位移（字高倍数，正 = 下） */
  moveY: number
  blur: number
  /** 旋转角度（度） */
  rotate: number
  /** 擦除进度 0~1；没有 clip 轨道时为 null */
  clip: number | null
}

const IDLE: AnimationState = {
  opacity: 1, scale: 1, moveX: 0, moveY: 0, blur: 0, rotate: 0, clip: null,
}

export function presetOf(catalog: AnimationCatalog | null,
                         presetId: string): AnimationPreset | null {
  if (!catalog) return null
  return catalog.presets.find((preset) => preset.id === presetId) ?? null
}

export function isAnimated(animation: TextAnimationSpec | null | undefined): boolean {
  return Boolean(animation && animation.preset && animation.preset !== ANIMATION_NONE)
}

/**
 * 真正会播的动画：绑了预设、且时长不是 0。
 * 0 帧 = 选了预设但先不播（剪映口径），界面别提示"有动画"（时间轴 ✦ 标记用它）。
 */
export function playsAnimation(animation: TextAnimationSpec | null | undefined): boolean {
  return isAnimated(animation) && animation?.frames !== 0
}

/**
 * 这个预设是不是由整行特效层出片（金粉/冰雪）。
 * 是的话旧的粒子 DOM 预览别再画，否则会和烘焙帧层重影。
 */
export function hasRowEffect(preset: AnimationPreset | null | undefined): boolean {
  return Boolean(preset?.effect)
}

/** 后端也是这套兜底：没有动画表/认不出预设就当没动画。 */
export function animationOf(animation: TextAnimationSpec | null | undefined,
                            catalog: AnimationCatalog | null): {
  animation: TextAnimationSpec
  preset: AnimationPreset | null
} {
  if (!isAnimated(animation)) return { animation: { preset: ANIMATION_NONE }, preset: null }
  const preset = presetOf(catalog, animation!.preset)
  if (!preset) return { animation: { preset: ANIMATION_NONE }, preset: null }
  return { animation: animation!, preset }
}

/**
 * 这次动画到底几帧（和剪映口径一致）：显式帧数优先 → 预设默认；
 * 再夹进 [0, 本行帧数]。0 是合法值 —— 绑了动画但这条先不播（面板显示 0.0s）。
 * 最长就是本行时长，不再用预设的 max_sec（慢动画也能拖满整行）。
 */
export function framesOf(animation: TextAnimationSpec, preset: AnimationPreset,
                         policy: AnimationPolicy, fps: number, lineFrames: number): number {
  const fallback = Math.round((preset.default_sec || policy.default_sec) * fps)
  const wanted = typeof animation.frames === 'number' && animation.frames >= 0
    ? animation.frames
    : fallback
  return Math.min(Math.max(wanted, 0), Math.max(lineFrames, 0))
}

/** 面板滑杆的范围（秒）：最短 0（先不播），最长就是本行时长。 */
export function secondsBounds(lineFrames: number, fps: number): { min: number; max: number } {
  return { min: 0, max: Math.max(lineFrames, 0) / fps }
}

function clamp01(value: number): number {
  return Math.min(Math.max(value, 0), 1)
}

/** 时间轴里读出来的动画设置：写坏了就当没动画（后端也是这个态度）。 */
export function normalizeAnimation(raw: unknown): TextAnimationSpec {
  if (!raw || typeof raw !== 'object') return { preset: ANIMATION_NONE }
  const source = raw as Record<string, unknown>
  const preset = typeof source.preset === 'string' && source.preset.trim()
    ? source.preset.trim()
    : ANIMATION_NONE
  const frames = Number(source.frames)
  // 0 是合法值（绑了动画但这条先不播），别再当"没设置"丢掉
  if (Number.isFinite(frames) && frames >= 0) {
    return { preset, frames: Math.round(frames) }
  }
  return { preset }
}

export function sameAnimation(left: TextAnimationSpec, right: TextAnimationSpec): boolean {
  return left.preset === right.preset && (left.frames ?? null) === (right.frames ?? null)
}

function bezierAxis(control1: number, control2: number, s: number): number {
  const rest = 1 - s
  return 3 * rest * rest * s * control1 + 3 * rest * s * s * control2 + s * s * s
}

/** cubic-bezier(x1,y1,x2,y2) 在时间 t 处的进度；y 允许超过 1（回弹）。 */
function easeProgress(ease: number[] | null | undefined, t: number): number {
  if (!ease || ease.length < 4) return t
  if (t <= 0) return 0
  if (t >= 1) return 1
  const [x1, y1, x2, y2] = ease
  let low = 0
  let high = 1
  for (let step = 0; step < 24; step += 1) {
    const middle = (low + high) / 2
    if (bezierAxis(x1, x2, middle) < t) low = middle
    else high = middle
  }
  const s = (low + high) / 2
  return bezierAxis(y1, y2, s)
}

export function sampleTrack(keys: AnimationTrackKey[], progress: number): number {
  if (keys.length === 0) return 0
  if (progress <= keys[0].at) return keys[0].value
  if (progress >= keys[keys.length - 1].at) return keys[keys.length - 1].value
  for (let index = 0; index < keys.length - 1; index += 1) {
    const before = keys[index]
    const after = keys[index + 1]
    if (progress <= after.at) {
      const span = after.at - before.at
      if (span <= 0) return after.value
      const eased = easeProgress(before.ease, (progress - before.at) / span)
      return before.value + (after.value - before.value) * eased
    }
  }
  return keys[keys.length - 1].value
}

/** 动画进度（0~1）→ 那一刻的画面状态。没在动画里的轨道保持原样。 */
export function stateAt(preset: AnimationPreset | null, progress: number): AnimationState {
  if (!preset) return IDLE
  const t = clamp01(progress)
  const track = (name: string) => preset.tracks[name]
  return {
    opacity: track('alpha') ? clamp01(sampleTrack(track('alpha')!, t)) : 1,
    scale: track('scale') ? Math.max(0, sampleTrack(track('scale')!, t)) : 1,
    moveX: track('move_x') ? sampleTrack(track('move_x')!, t) : 0,
    moveY: track('move_y') ? sampleTrack(track('move_y')!, t) : 0,
    blur: track('blur') ? Math.max(0, sampleTrack(track('blur')!, t)) : 0,
    rotate: track('rotate') ? sampleTrack(track('rotate')!, t) : 0,
    clip: track('clip') ? clamp01(sampleTrack(track('clip')!, t)) : null,
  }
}

export interface CharState extends AnimationState {
  char: string
  /** 这个字还没开始动 → 整字不可见（跟后端"没到时间就没有事件"一致）。 */
  visible: boolean
}

/**
 * 逐字动画在某一帧的每个字的状态。
 *
 * 节奏和后端一致：第 i 个字从 `spread * i/(n-1) * 总帧数` 开始，动
 * `char_ratio * 总帧数` 帧。整句动画返回 null（调用方按 stateAt 处理）。
 */
export function charsAt(preset: AnimationPreset | null, text: string,
                        frames: number, localFrame: number): CharState[] | null {
  if (!preset || frames <= 0) return null
  const count = text.length
  if (count <= 1) return null
  // 打字机：第 i 个字到点直接出现，没有过渡（和 animation_tags._reveal_events 一致）。
  if (preset.char_reveal) {
    return Array.from(text).map((char, index) => ({
      char,
      visible: localFrame >= (index * frames) / count,
      ...IDLE,
    }))
  }
  if (!preset.per_char) return null
  const { char_ratio: ratio, spread } = preset.per_char
  const duration = Math.max(1, ratio * frames)
  const tilt = preset.char_rotate ?? 0
  return Array.from(text).map((char, index) => {
    const start = (spread * index * frames) / Math.max(count - 1, 1)
    const progress = (localFrame - start) / duration
    if (progress < 0) {
      return { char, visible: false, ...stateAt(preset, 0) }
    }
    const state = stateAt(preset, clamp01(progress))
    // 冰雪飘动：每个字从自己的倾斜角回正（和后端 _tag_of 的 rotate 偏移一致）
    const offset = tilt * (index / Math.max(count - 1, 1)) * (1 - clamp01(progress))
    return { char, visible: true, ...state, rotate: state.rotate + offset }
  })
}

/** 粒子扫光预设：每个字在粒子扫到时淡入（和后端 `_sweep_events` 一致）。 */
export function sweepCharsAt(preset: AnimationPreset | null, text: string,
                             frames: number, localFrame: number): CharState[] | null {
  const texture = preset?.texture
  if (!texture || frames <= 0) return null
  const count = text.length
  if (count <= 1) return null
  const window = preset?.head?.window ?? 0.65
  const fadeFrames = Math.max(1, texture.fade * frames)
  return Array.from(text).map((char, index) => {
    const ratio = (index + 0.5) / count
    const appear = window * frames * ratio - fadeFrames / 2
    const opacity = clamp01((localFrame - appear) / fadeFrames)
    return {
      ...IDLE, char, visible: opacity > 0.01, opacity,
      blur: (texture.text_blur ?? 0) * (1 - opacity),
    }
  })
}

/** 一句话说清当前设置（面板标题栏、列表徽标都用它）。 */
export function describeAnimation(animation: TextAnimationSpec | null | undefined,
                                  catalog: AnimationCatalog | null,
                                  fps: number): string {
  const { animation: resolved, preset } = animationOf(animation, catalog)
  if (!preset) return '无动画'
  // 0 帧也要如实显示 0.0s（不能退回预设默认，否则用户拖到 0 看不出变化）
  const frames = typeof resolved.frames === 'number' && resolved.frames >= 0
    ? resolved.frames
    : Math.round((preset.default_sec || 0.5) * fps)
  return `${preset.name} · ${(frames / fps).toFixed(1)}s`
}

export interface ParticleState {
  left: number
  top: number
  size: number
  color: string
  opacity: number
  blur: number
  shape: 'diamond' | 'star'
}

/** `&HBBGGRR&` → CSS 颜色（预览用）。 */
export function assColorToCss(color: string): string {
  const body = color.replace(/^&H/i, '').replace(/&$/, '').padStart(8, '0')
  const blue = parseInt(body.slice(2, 4), 16)
  const green = parseInt(body.slice(4, 6), 16)
  const red = parseInt(body.slice(6, 8), 16)
  return `rgb(${red}, ${green}, ${blue})`
}

/** 和后端 `animation_particles` 同一个 LCG、同一套公式（视觉对得上）。 */
function lcg(seed: number): () => number {
  let state = seed >>> 0
  return () => {
    state = (Math.imul(1664525, state) + 1013904223) >>> 0
    return state / 0x100000000
  }
}

/** 三层粒子的大小 / 下落 / 横向偏移系数（和后端 `animation_particles` 一致）。 */
const LAYER_SIZE = [1.0, 0.66, 0.45]
const LAYER_FALL = [1.0, 0.85, 0.7]
const LAYER_SIDE = [0.0, 1.0, -1.0]

/** 扫光光头的一团柔光（预览用）。 */
export interface HeadState {
  left: number
  top: number
  radius: number
  color: string
  opacity: number
  blur: number
}

const HEAD_PUFFS: Array<[number, number, number]> = [
  [0.0, 0.0, 0.62], [0.5, 0.3, 0.45], [-0.45, 0.35, 0.42],
  [0.2, -0.45, 0.4], [-0.25, -0.4, 0.38], [0.62, -0.25, 0.32],
  [-0.6, 0.1, 0.3],
]

/** 光头现在扫到哪：返回几团柔光的位置（和 backend head_events 一个算法）。 */
export function headAt(preset: AnimationPreset | null, text: string, frames: number,
                       localFrame: number, style: SubtitleStyleSpec,
                       frameHeightPx: number): HeadState[] {
  const head = preset?.head
  if (!head || frames <= 0 || frameHeightPx <= 0) return []
  const ink = (style.size_pct / 100) * frameHeightPx
  const textWidth = text.length * ink * 0.62 * style.width_scale
  const radius = Math.max(4, (ink * head.size) / 2)
  const centerX = style.position_x * frameHeightPx * 0.5625
  const centerY = style.position_y * frameHeightPx
  const windowFrames = Math.max(1, head.window * frames)
  if (localFrame > windowFrames) return []
  const progress = Math.min(Math.max(localFrame / windowFrames, 0), 1)
  const left = centerX - textWidth / 2 - radius * 0.35
  const right = centerX + textWidth / 2 + radius * 0.35
  const x = left + (right - left) * progress
  const fade = Math.min(1, localFrame / Math.max(1, frames * 0.08))
  return HEAD_PUFFS.map(([dx, dy, scale]) => ({
    left: x + dx * radius,
    top: centerY + dy * radius,
    radius: radius * scale,
    color: assColorToCss(head.color),
    opacity: fade * (1 - head.alpha / 255) * 0.9,
    blur: head.blur,
  }))
}

/**
 * 粒子在某一帧的位置（百分比坐标 + 像素大小）。
 *
 * `from_head` 的粒子从扫光位置喷出来（金粉/冰雪），否则从字上方落下。
 */
export function particlesAt(preset: AnimationPreset | null, text: string,
                            frames: number, localFrame: number,
                            style: SubtitleStyleSpec,
                            frameHeightPx: number,
                            limit = 0): ParticleState[] {
  const spec = preset?.particles
  if (!spec || frames <= 0 || frameHeightPx <= 0) return []
  const ink = (style.size_pct / 100) * frameHeightPx
  const textWidth = text.length * ink * 0.62 * style.width_scale
  const centerX = style.position_x * frameHeightPx * 0.5625
  const centerY = style.position_y * frameHeightPx
  const spread = textWidth * spec.drift * 0.5 + ink * 0.4
  const layers = Math.max(1, Math.min(spec.layers ?? 1, 3))
  const windowFrames = Math.max(1, (preset?.head?.window ?? 0.65) * frames)
  const list: ParticleState[] = []
  for (let index = 0; index < spec.count; index += 1) {
    if (limit > 0 && list.length >= limit) break
    const layer = index % layers
    const rand = lcg(spec.seed + layer * 104729 + index * 7919)
    const sizeFactor = LAYER_SIZE[layer]
    const side = LAYER_SIDE[layer]
    let x0: number
    let y0: number
    let x1: number
    let y1: number
    let startFrac: number
    if (spec.from_head) {
      const spawn = rand() * windowFrames
      startFrac = spawn / frames
      const ratio = spawn / windowFrames
      const headX = centerX - textWidth / 2 + textWidth * ratio
      x0 = headX + side * ink * 0.45 + (spec.trail ?? 0) * ink
        + (rand() - 0.5) * ink * 0.9
      y0 = centerY + (rand() - 0.5) * ink * 1.1
      x1 = x0 + (side * 0.5 + (rand() - 0.5)) * ink * 0.6
      y1 = y0 + ink * spec.fall * LAYER_FALL[layer] * (0.15 + rand() * 0.6)
    } else {
      startFrac = rand() * 0.45
      x0 = centerX + (rand() - 0.5) * 2 * spread
      x1 = x0 + side * ink * 0.7 + (rand() - 0.5) * ink * 0.4
      y0 = centerY - ink * (0.8 + rand() * 0.6)
      y1 = y0 + ink * spec.fall * LAYER_FALL[layer] * (0.85 + rand() * 0.3)
    }
    const progress = (localFrame / frames - startFrac) / (1 - startFrac)
    if (progress < 0 || progress > 1) continue
    const opacity = clamp01(Math.min(progress / 0.15, (1 - progress) / 0.2))
    if (opacity < 0.02) continue
    list.push({
      left: ((x0 + (x1 - x0) * progress) / (frameHeightPx * 0.5625)) * 100,
      top: ((y0 + (y1 - y0) * progress) / frameHeightPx) * 100,
      size: Math.max(2, ink * spec.size * sizeFactor),
      color: assColorToCss(spec.color),
      opacity,
      blur: spec.blur,
      shape: spec.shape ?? 'diamond',
    })
  }
  return list
}
