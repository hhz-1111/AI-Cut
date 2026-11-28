/**
 * 后端 JSON 的形状。字段名照契约原样（snake_case），不做驼峰转换。
 * 契约：workspace/agent/api-contract.md（冻结版 v1）。
 */

import type { SubtitleStyleSpec } from './typesSubtitleStyle'
import type { ProjectOutput } from './typesProject'
import type { TextAnimationSpec } from './typesAnimation'

export type { SubtitleStyleSpec, FontOption } from './typesSubtitleStyle'
export type {
  AnimationCatalog, AnimationPolicy, AnimationPreset, AnimationTrackKey,
  ClipDirection, TextAnimationSpec,
} from './typesAnimation'
export * from './typesProject'

// ============ 素材库 ============

export interface MaterialItem {
  asset_id: string
  filename: string
  width: number
  height: number
  fps: string
  frames: number
  duration_sec: number
  has_audio: boolean
  project: string
  /** 分类路径，如「利益点/腰腹」；没有子分类时就是大类名。 */
  category: string
  /** 叶子名，如「腰腹」 */
  category_short: string
  /** 后端发现这个子目录没登记时给的提示（可选，旧数据没有）。 */
  category_warning?: string
  is_material: boolean
  content_hash: string
  profiled: boolean
  used_elsewhere: boolean
  summary: string
  tags: string[]
  intents: string[]
  on_screen_text: string
  /** AI 补充的画面属性（分类是用户上传时定的，这些只帮着挑得更准） */
  people: string
  roles: string
  scene_scale: string
  setting: string
  action: string
  shot_notes: string
  /** AI 觉得更像哪个分类；只给用户提示，不参与配镜 */
  suggested_category: string
  conflict_reason: string
  uploaded_by: string
  uploaded_at: string
  added_at: string
  used_count: number
  /** 只在上传接口里出现：库里已有同内容时给原 asset_id。 */
  duplicate_of?: string
}
export interface MaterialCategoryFacet { name: string; short: string; count: number }
export interface MaterialCountFacet { name: string; count: number }
export interface MaterialFacets {
  categories: MaterialCategoryFacet[]
  tags: MaterialCountFacet[]
  unprofiled: number
  total: number
}
export interface MaterialPage {
  total: number
  offset: number
  limit: number
  items: MaterialItem[]
  facets: MaterialFacets
}
export type MaterialSort =
  | 'added' | 'added_asc' | 'name' | 'name_desc' | 'duration' | 'used' | 'recommended'
export interface MaterialQuery {
  project?: string
  category?: string
  q?: string
  tag?: string
  min_frames?: number
  unused?: boolean
  profiled?: boolean
  uploader?: string
  exclude?: string
  sort?: MaterialSort
  limit?: number
  offset?: number
}
export interface LibraryCategory {
  /** 分类路径，如「利益点/腰腹」 */
  name: string
  short: string
  count: number
  unprofiled: number
  /** 子分类（P4 后才有；老配置没有这一层） */
  children?: LibraryCategory[]
}
export interface LibraryProject {
  id: string
  teacher: string
  teachers: string[]
  total: number
  unprofiled: number
  categories: LibraryCategory[]
}
export interface LibraryOverview { projects: LibraryProject[]; total: number; unprofiled: number }
export interface TrashedItem {
  trash_id: string
  asset_id: string
  filename: string
  project: string
  category: string
  trashed_at: string
  uploaded_by: string
}
export interface CreateCategoryPayload { project: string; name: string; note: string }
export interface CreatedCategory { name: string; short: string; note: string }
export interface CreateCategoryResult { project: string; category: CreatedCategory }

// ============ 时间轴 ============

export interface TimelineCanvas { w: number; h: number; bg?: string }
export interface BrollSemantics {
  project?: string
  category?: string
  category_short?: string
  segment_index?: number
  /** 合并组：这条 broll 由哪些原始 plan 段合成（从 0 开始的段号）。 */
  merged_from?: number[]
  /** 区间来源：ai / adjusted / manual / merged（broll-intervals 写回时记录）。 */
  origin?: string
}
export interface BrollAsset { asset_id?: string; src_in_frame?: number }
export interface Broll {
  id: string
  start_frame: number
  end_frame: number
  status: string
  confidence?: number
  semantics?: BrollSemantics
  asset?: BrollAsset
  fit?: { mode?: string }
  transition_in?: Record<string, unknown>
  transition_out?: Record<string, unknown>
  overlays?: Array<Record<string, unknown>>
  locked?: boolean
}
export interface SubtitleHighlight {
  start: number
  end: number
  color?: string
  outline_color?: string
  /** 这几个字单独套的花字（整行 huazi 优先） */
  huazi?: { style: string }
  /** 这几个字单独的字号（占画布高度的百分比，和 style.size_pct 一个口径） */
  size_pct?: number
}
export interface SubtitleLine {
  id: string
  start_frame: number
  end_frame: number
  text: string
  char_times?: Array<Record<string, unknown>>
  /** 逐字/逐段的颜色覆盖：start/end 是字符下标（半开）。 */
  highlight?: SubtitleHighlight[]
  style_override?: Record<string, unknown> | null
  pos_override?: Record<string, unknown> | null
  locked?: boolean
  /** 逐行颜色覆盖（量测原片时写进来的）；预览里会被忽略，出片照用。 */
  color?: string
  outline_color?: string
  /** 单行的入场动画覆盖；不写就跟整片设置走。 */
  animation?: TextAnimationSpec
  /** 这一行套的花字样式（id 见 config/huazi_styles.json）；不写 = 普通字幕。 */
  huazi?: { style: string }
}
/** 字幕样式：预览和渲染共用这一套值（后端契约）。 */
export interface TimelineSubtitles {
  enabled?: boolean
  lines?: SubtitleLine[]
  style?: Partial<SubtitleStyleSpec>
  /** 整片字幕的入场动画；没有 = 不加动画（老工程）。 */
  animation?: TextAnimationSpec
  /** 样式来源：{kind:"measured"|"manual", ...}；老工程没有。 */
  style_source?: Record<string, unknown> | null
}
/** 断句重排入参/出参：只算不写时间轴。 */
export interface ReflowSubtitlesBody {
  lines: SubtitleLine[]
  fps?: string
  /** 按 lines 顺序的每行文字词边界（字符索引），没有就不传。 */
  word_cuts?: number[][]
}
export interface ReflowSubtitlesResult { lines: SubtitleLine[]; changed: boolean }
/** SRT 导入入参/出参：会替换整份字幕，version 对不上 409。 */
export interface ImportSrtBody { version: number; content: string }
export interface ImportSrtResult {
  version: number
  lines: SubtitleLine[]
  warnings: string[]
}
export interface Timeline {
  schema_version: string
  project_id: string
  mode?: string
  /** 工程归属相关的标记：数字人工程会带 digital_task_id。老工程没有。 */
  meta?: Record<string, unknown>
  fps: string
  duration_frames: number
  canvas: TimelineCanvas
  base: Record<string, unknown>
  brolls: Broll[]
  subtitles: TimelineSubtitles
  audio_tracks: Array<Record<string, unknown>>
  image_overlays?: Array<Record<string, unknown>>
}
/** 换源片之后后端回的新状态。 */
export interface TimelineState {
  version: number
  duration_frames: number
  fps: string
  canvas: TimelineCanvas
  base: Record<string, unknown>
}

// ============ 工程 / 渲染 ============

export type ProjectStatus = 'draft' | 'rendering' | 'done' | 'failed'
export interface ProjectSummary {
  id: string
  title: string
  version: number
  status: ProjectStatus
  output: ProjectOutput
  created_at: string
  updated_at: string
  /** 工程归属：rework = 智能换空镜，digital_human = 数字人成片；老工程没有这个字段。 */
  kind?: string
}
export interface ProjectDetail extends ProjectSummary {
  timeline: Timeline
  /** 时间轴内容指纹（后端算）；成片复用按它比较，不看版本号有没有 +1 */
  timeline_hash?: string
}
/** 历史版本列表的一行。 */
export interface ProjectHistoryEntry { version: number; saved_at: string }
export interface RestoreHistoryResult { version: number }

// ============ 后台任务 ============

export type JobStatus = 'running' | 'done' | 'failed'
export interface MatchJob { job_id: string; status: string }
export interface JobState {
  job_id: string
  kind: string
  status: JobStatus
  progress: number
  message: string
  error: string
  /** done 时是分镜计划。 */
  result: MatchPlan | null
}

// ============ 配镜计划 ============

export interface MatchPiece {
  asset_id: string
  filename: string
  category: string
  category_short: string
  start_frame: number
  end_frame: number
  start_sec: number
  end_sec: number
  src_in_frame: number
}
export interface MatchSegment {
  start_frame: number
  end_frame: number
  start_sec: number
  end_sec: number
  duration_sec: number
  /** 这一段原片在说什么。 */
  script: string
  /** 原片这一段本来配的是什么画面。 */
  scene: string
  /** 旧字段：原片这一镜的分类（旧计划用；新计划优先 source_category）。 */
  strategy: string
  mode: string
  /** 这一段实际用的素材分类（路径，如「利益点/腰腹」）。 */
  category: string
  category_short: string
  /** 这一段几句（P2 切分后才有；旧计划没有）。 */
  lines?: number
  /** 原片这一镜的大类（P3 起才有；旧计划用 strategy 兜底）。 */
  source_category?: string
  /** 本段素材分类的父级（有子分类时才有）。 */
  category_parent?: string
  /** 文案更像的子类（P5 后才有，只作提示、不改变分类）。 */
  subcategory_hint?: string
  /** 文案理解：这段在说谁、在说什么、推荐哪类画面（后端未必给，旧缓存没有）。 */
  reading?: {
    subject: string
    intent: string
    categories: string[]
    reason: string
    source?: string
  }
  /** 模型挑素材时给的理由（人话）。 */
  picks?: { asset_id: string; why: string }[]
  pieces: MatchPiece[]
}
export interface MatchSourceInterval {
  start_frame: number
  end_frame: number
  shots?: number
  lines?: number
}
export interface MatchPlan {
  project: string
  total_frames: number
  fps: number
  total_sec: number
  /** 原片切分前的空镜区间（P2 后才有；旧计划没有）。 */
  source_intervals?: MatchSourceInterval[]
  segments: MatchSegment[]
  elapsed_sec: number
  /** true = 命中缓存，没有重跑模型。 */
  cached?: boolean
  /** 分析降级提醒（比如有镜头模型没判稳、已按保留处理），有就要显示给用户。 */
  warnings?: string[]
}
export interface ApplyPlanBody {
  version: number
  job_id: string
  overrides: Record<string, string>
  /** 保留原空镜的段号（从 0 开始）。这些段不写 broll、不补字幕。 */
  skips?: number[]
  /** regenerate = 重新生成字幕（首次进入）；keep = 只更新空镜，保留已改字幕。 */
  subtitles_mode?: 'regenerate' | 'keep'
  /** 合并组：每个子数组是合成一段的原始 plan 段号（从 0 开始，必须连续）。 */
  merges?: number[][]
}
export interface ApplyPlanResult { version: number; brolls: number; subtitle_lines: number; warnings: string[] }

// ============ 空镜区间编辑 ============
export type { IntervalOrigin, BrollIntervalInput, BrollIntervalsBody } from './typesIntervals'

// ============ 旧接口的类型（保留，定义见 typesLegacy.ts） ============
export type {
  MediaAsset, CatalogProject, HistoryEntry, ReplaceSuggestion, DetectResult,
} from './typesLegacy'
