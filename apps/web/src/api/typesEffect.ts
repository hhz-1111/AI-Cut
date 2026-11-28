/**
 * 整行特效层（金粉飘落 / 冰雪飘动）的预览数据。
 *
 * 后端把这一行烘焙成「带 alpha 的帧序列（动画段）+ 同一裁切块的定格图」，
 * 前端按时间取帧画出来 —— 就是成片里那几帧，不是近似数学。
 */

/** 这一行动画段的帧序列；播完用定格图接着显示。 */
export interface PreviewEffectAnim {
  /** 动画段（秒） */
  start_sec: number
  end_sec: number
  fps: number
  frame_count: number
  /** 非均匀采样时每帧相对动画起点的秒数（没有就按 fps 均匀取） */
  frame_times?: number[]
  /** 帧地址模板，`{index}` 换成帧号，形如 /api/subtitles/effect/frames/<key>/{index}.png */
  frame_url: string
  /** 播完后的定格图 */
  still_url: string
  /** 定格图贴在画布上的位置/尺寸（= 裁切块） */
  x: number
  y: number
  w: number
  h: number
  /** 帧图本身的裁切块尺寸（目前和 x/y/w/h 一样） */
  frame_x: number
  frame_y: number
  frame_w: number
  frame_h: number
}

/** snow 行的 WebGL 材质材料（只有预览请求带 `gl=1` 且材料就绪时才给）。 */
export interface PreviewEffectGl {
  /** 烘焙缓存 key（16 位 hex）：文字层图/标量和 2D 帧共用同一行缓存目录 */
  key: string
  /** GL 渲染画布（预览小画布，如 [203, 360]） */
  canvas: number[]
  /** 文字层图的 ROI（画布内坐标） */
  roi: number[]
  frame_count: number
  /** 文字层图地址模板，`{index}` 换成帧号（ROI 裁剪、直通 alpha PNG） */
  frame_url: string
  /** 每帧材质标量 JSON 的地址 */
  scalars_url: string
  /**
   * 雪花粒子层地址模板（整画布、直通 alpha PNG；`{index}` 换成帧号）。
   * 非空 = 材料里带粒子，GL 必须在材质之后合成；空串 = 材料没带（按失败回退 2D）。
   */
  particle_url?: string
}

/** 预览里的一行字幕特效：整行（文字 + 辉光 + 粒子）都在烘焙图里。 */
export interface PreviewEffect {
  /** "gold" / "snow" */
  effect: string
  text: string
  start_sec: number
  end_sec: number
  /** 画布尺寸 */
  w: number
  h: number
  /** = anim.still_url */
  image_url: string
  /** null = 没有帧序列，按 image_url 静止显示 */
  anim: PreviewEffectAnim | null
  /** WebGL 材质材料；null = 这次不走 GL（没请求 gl、材料还没好、或这行不支持） */
  gl?: PreviewEffectGl | null
}
