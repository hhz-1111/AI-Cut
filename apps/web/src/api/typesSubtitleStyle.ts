/** 字幕样式与字体选项（后端字幕样式 spec）。 */

export interface SubtitleStyleSpec {
  font: string
  size_pct: number
  bold: boolean
  color: string
  outline_color: string
  outline_pct: number
  shadow_pct: number
  position_x: number
  position_y: number
  width_scale: number
  letter_spacing_pct: number
  /** 行距，占画面高度的百分比。 */
  line_spacing_pct: number
  box_enabled: boolean
  box_color: string
  box_alpha: number
  /** 底框圆角半径，占字墨迹高度的百分比；0 = 直角。 */
  box_radius_pct: number
}

/** GET /api/fonts 的一条可选字体。 */
export interface FontOption { label: string; internal: string; note?: string }
