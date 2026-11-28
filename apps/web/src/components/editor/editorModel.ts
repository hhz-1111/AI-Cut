/**
 * 手动编辑页的共享类型与纯换算：区间 → 显示段、成片复用判断。
 * 区间本身的操作在 intervalModel.ts，这里不碰 React。
 */

import { mediaThumbUrl } from '../../api/client'
import type {
  IntervalOrigin,
  MatchPlan,
  MatchSegment,
  ProjectDetail,
  RenderResult,
  SubtitleLine,
  Timeline,
} from '../../api/types'
import { framesToSec, parseFps } from '../../lib/format'
import { leafOf } from '../../lib/categoryTree'
import { RENDER_KEY_PREFIX } from '../../lib/renderRevision'
import { subtitleLines } from '../../lib/timeline'
import { outputSameContent } from './exportModel'
import type { EditorInterval } from './intervalModel'
import {
  loopCountOf, normalizeSrcFps, sourceSecOfFrame,
} from './sourceTime'

export type EditorMode = 'plan' | 'timeline' | 'empty'
export type EditorTab = 'library' | 'music' | 'subtitles'
export type BusyKind =
  'generate' | 'apply' | 'save' | 'render' | 'import' | 'export' | ''
export type OutputKind = 'preview' | 'export'

export interface OutputDialogState {
  kind: OutputKind
  loading: boolean
  result: RenderResult | null
  error: string
}

export interface SegmentView {
  index: number
  startFrame: number
  endFrame: number
  startSec: number
  endSec: number
  neededFrames: number
  category: string
  categoryShort: string
  /** 原片这一镜的大类（P3）；旧计划用 strategy 兜底，都没有就是空串。 */
  sourceCategory: string
  /** 这一段几句（P2 后才有；旧计划 null）。 */
  lines: number | null
  /** 文案更像的子类（P5 后才有，只作提示）。 */
  subcategoryHint: string
  script: string
  scene: string
  assetId: string
  /** 源片 asset_id：保留原片的块悬停预览要用。 */
  sourceAssetId: string
  /** 空镜素材从第几帧开始放（**素材原生帧**）；缩略图/预览按它和素材 fps 换算。 */
  srcInFrame: number
  /** 空镜素材的原生帧率；null = 元数据还没到（不拿工程 fps 猜）。 */
  srcFps: number | null
  /** 素材原生总帧数；null = 不知道。 */
  srcFrames: number | null
  /** 入点换算成素材秒（srcInFrame / srcFps）；fps 未知时 null。 */
  srcSec: number | null
  filename: string
  frames: number | null
  loopCount: number
  subtitleText: string
  thumbUrl: string
  /** 保留原空镜：不替换，成片里还是原片画面。 */
  kept: boolean
  origin: IntervalOrigin
  /** 手动添加还没选素材。 */
  missingAsset: boolean
}

const CHIP_CLASSES = ['chip-c5', 'chip-c1', 'chip-c2', 'chip-c3', 'chip-c4']

export function chipClassOf(index: number): string {
  return CHIP_CLASSES[index % CHIP_CLASSES.length]
}

export function sourceAssetOf(timeline: Timeline | null): string {
  const assetId = timeline?.base.asset_id
  return typeof assetId === 'string' ? assetId : ''
}

export function hasTimelineContent(project: ProjectDetail | null): boolean {
  if (!project) return false
  return project.timeline.brolls.length > 0 || subtitleLines(project.timeline).length > 0
}

export function fileStemOf(assetId: string): string {
  return assetId.split('/').filter(Boolean).pop() ?? assetId
}

export function fpsOf(timeline: Timeline | null, plan: MatchPlan | null): number {
  return parseFps(timeline?.fps ?? plan?.fps ?? 30)
}

export function totalSecOf(timeline: Timeline | null, plan: MatchPlan | null): number {
  if (plan && plan.total_sec > 0) return plan.total_sec
  if (!timeline || timeline.duration_frames <= 0) return 0
  return framesToSec(timeline.duration_frames, fpsOf(timeline, plan))
}

export function durationFramesOf(timeline: Timeline | null, plan: MatchPlan | null): number {
  if (timeline && timeline.duration_frames > 0) return timeline.duration_frames
  return Math.round((plan?.total_sec ?? 0) * fpsOf(timeline, plan))
}

/** 成片能不能直接复用：和 exportModel.reusableOutput 同一个口径（内容指纹优先）。
 *  老工程没有 version、也没有 timeline_hash 时一律重渲染。 */
export function existingOutput(project: ProjectDetail | null): RenderResult | null {
  const output = project?.output
  if (!project || !output?.path || !outputSameContent(project)) return null
  if (!(output.render_key ?? '').startsWith(RENDER_KEY_PREFIX)) return null
  const canvas = output.canvas ?? project.timeline.canvas
  return {
    output: output.path,
    filename: output.filename || output.path.split(/[\\/]/).pop() || '成片.mp4',
    frames: output.frames ?? 0,
    canvas: { w: canvas.w, h: canvas.h },
    elapsed_sec: output.elapsed_sec ?? 0,
    size_bytes: output.size_bytes ?? 0,
    warnings: output.warnings ?? [],
  }
}

function subtitleTextInRange(lines: SubtitleLine[], startFrame: number, endFrame: number): string {
  const line = lines.find((row) => row.start_frame >= startFrame && row.start_frame < endFrame)
  return line?.text ?? ''
}

function planSegmentOf(plan: MatchPlan | null, interval: EditorInterval): MatchSegment | undefined {
  if (!plan) return undefined
  return plan.segments.find(
    (segment) => segment.start_frame < interval.endFrame && segment.end_frame > interval.startFrame,
  )
}

interface IntervalDisplay {
  category: string
  categoryShort: string
  shownAsset: string
  startSec: number
  endSec: number
  neededFrames: number
  loopCount: number
  missingAsset: boolean
  /** 缩略图取素材里的第几秒（按**素材 fps** 从入点算）。 */
  thumbSec: number
  srcFps: number | null
  srcFrames: number | null
  srcSec: number | null
  sourceCategory: string
  lines: number | null
  subcategoryHint: string
}

/** 素材原生帧率：T33（重选时段）在 EditorInterval 上补的 `srcFps`；没到就是 null。 */
function srcFpsOfInterval(interval: EditorInterval): number | null {
  return normalizeSrcFps(interval.srcFps)
}

/**
 * 循环次数：按**从入点起剩下的素材帧**算（以前按素材总帧算，入点靠后就会报少）。
 * 素材 fps/总帧未知时退回旧口径（`frames` 直接比区间工程帧）——不拿工程 fps 硬猜。
 */
function loopCountOfInterval(interval: EditorInterval, neededFrames: number,
                             projectFps: number): number {
  const computed = loopCountOf({
    projectFrames: neededFrames,
    projectFps,
    srcInFrame: interval.srcInFrame,
    srcFps: srcFpsOfInterval(interval),
    srcFrames: interval.frames,
  })
  if (computed !== null) return computed
  return interval.frames ? Math.max(1, Math.ceil(neededFrames / interval.frames)) : 1
}

/** 区间 → 展示用的派生值；原片大类优先 source_category，旧计划回退 strategy。 */
function displayOf(interval: EditorInterval, matched: MatchSegment | undefined,
                   sourceAsset: string, fps: number): IntervalDisplay {
  const startSec = framesToSec(interval.startFrame, fps)
  const neededFrames = Math.max(1, interval.endFrame - interval.startFrame)
  const srcFps = srcFpsOfInterval(interval)
  const srcSec = sourceSecOfFrame(interval.srcInFrame, srcFps)
  const rawCategory = interval.category || matched?.category || ''
  const parent = matched?.category_parent || ''
  // 只有"没手动换过素材、确实是新计划的叶子分类"时才拼父路径；
  // 手动选成另一个大类（素人体式 → 利益点）时不能再拿计划里的父类拼。
  const followPlan = !interval.category || interval.category === matched?.category
  const category = followPlan && parent && rawCategory
    && parent !== rawCategory && !rawCategory.includes('/')
    ? `${parent}/${rawCategory}`
    : rawCategory
  return {
    category,
    categoryShort: leafOf(category || interval.categoryShort || matched?.category_short || ''),
    shownAsset: interval.kept ? sourceAsset : interval.assetId,
    startSec,
    endSec: framesToSec(interval.endFrame, fps),
    neededFrames,
    loopCount: loopCountOfInterval(interval, neededFrames, fps),
    missingAsset: !interval.kept && !interval.assetId,
    // 保留原片没有入点：还是原来按工程时间取帧；普通空镜按素材入点取（未知才退回旧的 1 秒）。
    thumbSec: interval.kept ? startSec : (srcSec ?? 1),
    srcFps,
    srcFrames: interval.frames,
    srcSec,
    sourceCategory: matched?.source_category || matched?.strategy || '',
    lines: typeof matched?.lines === 'number' ? matched.lines : null,
    subcategoryHint: matched?.subcategory_hint || '',
  }
}

function intervalView(
  interval: EditorInterval,
  index: number,
  plan: MatchPlan | null,
  sourceAsset: string,
  lines: SubtitleLine[],
  fps: number,
  mediaVersions: Record<string, string>,
  versionReady?: (assetId: string) => boolean,
): SegmentView {
  const matched = planSegmentOf(plan, interval)
  const shown = displayOf(interval, matched, sourceAsset, fps)
  // 版本没问到就先不拼缩略图 URL：先拼一份不带 v 的、版本到了再换，同一张图会被请求两遍。
  const thumbReady = Boolean(shown.shownAsset)
    && (!versionReady || versionReady(shown.shownAsset))
  return {
    index,
    startFrame: interval.startFrame,
    endFrame: interval.endFrame,
    startSec: shown.startSec,
    endSec: shown.endSec,
    neededFrames: shown.neededFrames,
    category: shown.category,
    categoryShort: shown.categoryShort,
    sourceCategory: shown.sourceCategory,
    lines: shown.lines,
    subcategoryHint: shown.subcategoryHint,
    script: matched?.script ?? '',
    scene: matched?.scene ?? '',
    assetId: interval.assetId,
    sourceAssetId: sourceAsset,
    srcInFrame: interval.srcInFrame,
    srcFps: shown.srcFps,
    srcFrames: shown.srcFrames,
    srcSec: shown.srcSec,
    filename: interval.kept
      ? fileStemOf(sourceAsset)
      : interval.assetId ? fileStemOf(interval.assetId) : '还没选素材',
    frames: interval.frames,
    loopCount: shown.loopCount,
    subtitleText: subtitleTextInRange(lines, interval.startFrame, interval.endFrame),
    thumbUrl: shown.shownAsset && thumbReady
      ? mediaThumbUrl(shown.shownAsset, shown.thumbSec, 320, mediaVersions[shown.shownAsset])
      : '',
    kept: interval.kept,
    origin: interval.origin,
    missingAsset: shown.missingAsset,
  }
}

export function buildIntervalSegments(
  intervals: EditorInterval[],
  plan: MatchPlan | null,
  timeline: Timeline | null,
  lines: SubtitleLine[],
  fps: number,
  mediaVersions: Record<string, string> = {},
  versionReady?: (assetId: string) => boolean,
): SegmentView[] {
  const sourceAsset = sourceAssetOf(timeline)
  return intervals.map((interval, index) =>
    intervalView(interval, index, plan, sourceAsset, lines, fps, mediaVersions, versionReady))
}
