/** 花字（立体字幕）类型：样式列表 + 预览图。后端见 config/huazi_styles.json。 */

export interface HuaziStyleOption {
  id: string
  name: string
  /** sdf = 着色器类（蓝底红底）；textstyle = 剪映 TextStyle 类（黄底金） */
  kind: string
  /** 面板缩略图（后端按「样式 + 花字」渲染的小图） */
  preview_url: string
}

export interface HuaziCatalog {
  styles: HuaziStyleOption[]
  /** 这台机器能不能画花字（缺 opencv/字体时为 false，那时花字行退回普通字幕） */
  available: boolean
  reason: string
  /** 花字算法版本：缩略图地址带上它，配置/算法更新后浏览器不会用旧图 */
  revision: string
}

/** 带动画的花字：入场动画段的烘焙帧序列 + 播完后的整行定格图。 */
export interface PreviewHuaziAnim {
  start_sec: number
  end_sec: number
  fps: number
  frame_count: number
  /** 帧地址模板，`{index}` 换成帧号 */
  frame_url: string
  still_url: string
  /** 定格图（整行 PNG）的位置和大小 */
  x: number
  y: number
  w: number
  h: number
  /** 动画帧的裁切区域（和定格图不是同一块） */
  frame_x: number
  frame_y: number
  frame_w: number
  frame_h: number
}

/** 动画花字的 WebGL 材料（只有预览请求带 `gl=1` 且材料就绪时才给）。 */
export interface PreviewHuaziGl {
  /** 烘焙缓存 key（16 位 hex）：motions/字图和 2D 烘焙帧共用同一行缓存 */
  key: string
  /** GL 渲染目标尺寸（= 烘焙帧的裁切区域原生大小） */
  canvas: number[]
  /** 裁切区域在工程画布里的位置（和 anim.frame_x/y 同源） */
  left: number
  top: number
  frame_count: number
  /** 每帧绘制顺序的 quad 列表 + 字图清单的地址 */
  motions_url: string
}

/** 预览里的一行花字：静态是整画布透明 PNG；带动画时按 `anim` 逐帧画。 */
export interface PreviewHuazi {
  style: string
  text: string
  start_sec: number
  end_sec: number
  w: number
  h: number
  image_url: string
  anim?: PreviewHuaziAnim
  /** WebGL 材料；静态花字永远没有（继续走整画布 PNG） */
  gl?: PreviewHuaziGl | null
}
