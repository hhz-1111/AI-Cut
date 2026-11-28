/**
 * 工程成片 / 导出设置的 JSON 形状。
 *
 * 从 types.ts 拆出来只为行数：这个文件已经超过 300 行（AGENTS §2.2），
 * 而导出相关类型是一块独立的、只在导出链路上用的类型。
 * types.ts 会 `export *` 转发，原来从 `api/types` import 的地方不用改。
 */

// ============ 工程成片 ============

export interface ProjectOutput {
  path?: string
  /** 出片时的工程版本。老成片只有这个；新成片另带 timeline_hash 做内容比较。 */
  version?: number
  /** 出片时的时间轴内容指纹：版本号变了但内容一样时，成片仍可直接复用。 */
  timeline_hash?: string
  filename?: string
  frames?: number
  /** 成片的输出帧率（"25"/"60"/"30000/1001"）。老成片没有，按工程帧率算。 */
  fps?: string
  canvas?: { w: number; h: number }
  elapsed_sec?: number
  size_bytes?: number
  warnings?: string[]
  /** 上次出片用的角标设置；预览/复用判断要靠它，老工程没有。 */
  settings?: ExportSettings
  /** 角标设置指纹（后端写），老工程没有。 */
  render_key?: string
  /** 上次成片交付到哪个文件（没导出到文件夹时为 null）。 */
  export?: RenderExportInfo | null
}

export interface RenderResult {
  output: string
  filename: string
  /** 成片真实帧数（换了输出帧率帧数会变，时长不变）。 */
  frames: number
  canvas: { w: number; h: number }
  elapsed_sec: number
  size_bytes: number
  /** 哪些设置暂时没生效。必须显示给用户。 */
  warnings: string[]
  /** 成片被复制到用户目录的结果；老接口不返回。 */
  export?: RenderExportInfo | null
  /** 这次出片用的角标设置指纹。 */
  render_key?: string
  /** 成片的输出帧率（"25"/"60"/"30000/1001"）；显示时长要用它除。 */
  fps?: string
}

// ============ 导出设置（角标 / 文件名 / 文件夹 / 帧率） ============

/** 警示语只有两种，必选其一：腾讯（右下三行）/ 字节（下方单行）。 */
export type ExportWarning = 'tencent' | 'bytedance'

export interface ExportSettings {
  logo: boolean
  /** 选中的 LOGO 样式（logo / logo_banner_red / logo_banner_white）。 */
  logo_key?: string
  warning: ExportWarning
  /** 上次导出选的画布；老设置没有 = 源片画布。 */
  canvas?: { w: number; h: number }
  /** 上次导出选的成片帧率（"25"/"60"/"30000/1001"）；老设置没有 = 工程帧率。 */
  fps?: string
}

/** 一张角标图：key 是接口键名，preview_url 直接丢给 <img src>。 */
export interface ExportOverlayMeta {
  key: string
  label: string
  preview_url: string
  /** LOGO 的默认开关。 */
  default_on?: boolean
  /** 可选：内容在整张 1080×1920 里的相对位置，只用于弹窗小预览裁切。 */
  box?: { x: number; y: number; w: number; h: number }
}

export interface ExportOptions {
  /** 默认保存文件夹（后端给的绝对路径）。 */
  default_folder: string
  /** 默认文件名（不带 .mp4）。 */
  default_filename: string
  logo: ExportOverlayMeta
  /** 可选的 LOGO 样式（含默认款）。 */
  logo_options?: ExportOverlayMeta[]
  warnings: ExportOverlayMeta[]
  default_warning: ExportWarning
  /** 上次导出用的设置；没有就是 null。 */
  last: (ExportSettings & { filename?: string; folder?: string }) | null
}

export interface ExportCheckBody {
  logo: boolean
  logo_key?: string
  warning: ExportWarning
  /** 和出片同一套画布；不给 = 工程/源片画布。 */
  canvas_w?: number
  canvas_h?: number
}
export interface ExportCheckResult {
  ok: boolean
  /** 阻断导出的问题（字幕会压住警示语之类），已是要显示给用户的人话。 */
  problems: string[]
  /** 不影响导出、但该提醒的事。 */
  warnings: string[]
}

/** 出片请求体。不传 body = 老行为（不加角标、输出 output.mp4）。 */
export interface ExportRenderBody {
  filename: string
  folder: string
  logo: boolean
  logo_key?: string
  warning: ExportWarning
  /** 渲染前校验：和当前工程版本不一致就 409，别拿旧时间轴渲一版。 */
  version?: number
  /** 导出画布；都不给 = 工程/源片画布（定案 #7）。 */
  canvas_w?: number
  canvas_h?: number
  /** 成片输出帧率；不给 = 工程帧率。只是输出端换帧率，时间轴/字幕不动。 */
  fps?: string
}

export interface RenderExportInfo {
  /** 用户目录里的成片完整路径。 */
  path: string
  folder: string
  filename: string
  /** 目标已有同名文件，后端自动改了名。 */
  renamed: boolean
}

/** 本机文件夹选择框的结果：取消时 cancelled=true（不报错）；弹不出来后端给 503。 */
export interface PickFolderResult {
  path?: string
  cancelled: boolean
}
