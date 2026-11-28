/** 字幕入场动画：前后端共用的一套数据（后端 `config/text_animations.json`）。 */

/** 时间轴里存的那份设置。frames 不写 = 用预设默认时长。 */
export interface TextAnimationSpec {
  preset: string
  frames?: number
}

/** 一个关键帧：动画第 at（0~1）处，属性是 value。ease 是这一段的三次贝塞尔。 */
export interface AnimationTrackKey {
  at: number
  value: number
  ease?: number[] | null
}

export type ClipDirection = 'ltr' | 'btt' | 'rtl' | 'ttb'

/** 一套动画预设。tracks 的键：alpha / scale / move_x / move_y / blur / clip / rotate。 */
export interface AnimationPreset {
  id: string
  name: string
  /** 剪映里对应的名字 */
  jianying: string[]
  default_sec: number
  /** 旧口径的展示字段：新口径时长上限只由这一行的帧数决定，面板不再用它 */
  max_sec: number | null
  clip_direction: ClipDirection
  /** 非 null = 逐字动画 */
  per_char: { char_ratio: number; spread: number } | null
  /** 打字机式"一个字一个字直接出现"（不是逐字各自做动作） */
  char_reveal?: boolean
  /** 逐字动画里每个字的初始倾斜角（度）；冰雪飘动用 */
  char_rotate?: number
  /** 文字辉光（金粉飘落）；null = 不画 */
  glow?: { color: string; blur: number; border: number } | null
  /** 扫光光头（金粉/冰雪原版的"粒子团扫过"） */
  head?: {
    color: string
    size: number
    blur: number
    alpha: number
    window: number
  } | null
  /** 导出时叠加的剪映粒子序列贴图（本机素材）；null = 纯 ASS */
  texture?: {
    name: string
    frames: number
    pattern: string
    scale: number
    aspect: number
    fade: number
    text_blur: number
  } | null
  /** 粒子层参数（金粉飘落 / 冰雪飘动）；null = 没有粒子 */
  particles?: {
    count: number
    size: number
    color: string
    blur: number
    fall: number
    drift: number
    seed: number
    layers?: number
    shape?: 'diamond' | 'star'
    from_head?: boolean
    trail?: number
  } | null
  /** 非空 = 这行动画由整行特效层出片（预览按帧显示，不再用旧的粒子近似） */
  effect?: string
  /** 金粉/冰雪的样例预览条帧数（>0 才有；图见 `/api/subtitle-animations/{id}/preview.png`） */
  preview_frames?: number
  tracks: Record<string, AnimationTrackKey[]>
}

/**
 * 时长策略。`min_sec` / `max_sec` / `min_hold_frames` 都是旧口径的字段
 * （后端保留只为接口不突然少字段，夹时长已经不再用它们）；只有 `default_sec`
 * 在"没写 frames"时当预设默认时长用。
 */
export interface AnimationPolicy {
  min_sec: number
  max_sec: number
  default_sec: number
  min_hold_frames: number
}

export interface AnimationCatalog {
  policy: AnimationPolicy
  presets: AnimationPreset[]
}

/** 不带动画。 */
export const ANIMATION_NONE = 'none'

export const DEFAULT_ANIMATION_POLICY: AnimationPolicy = {
  // 新口径：最短 0 秒（绑了预设但先不播），最长看这一行自己的帧数
  min_sec: 0,
  max_sec: 0.7,
  default_sec: 0.5,
  min_hold_frames: 0,
}

export const DEFAULT_ANIMATION: TextAnimationSpec = { preset: ANIMATION_NONE }
