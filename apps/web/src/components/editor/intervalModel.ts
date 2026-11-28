/**
 * 空镜区间模型：手动编辑器以 interval 为唯一真相源。
 * 纯数据：从 plan/timeline 生成初始区间、区间结构、生成写回 payload。
 * 单次编辑操作（拖边界/拆分/合并/保留/恢复 AI）在 intervalEdit.ts。
 */

import type {
  Broll, BrollIntervalInput, IntervalOrigin, MatchPlan, Timeline,
} from '../../api/types'

export type { IntervalOrigin }

/** 素材自己的 fps / 总帧数（来自素材 meta 接口；没有它就不算秒数，别拿工程 fps 猜）。 */
export interface IntervalMaterialMeta {
  fps: number
  frames: number
}

export interface EditorInterval {
  id: string
  startFrame: number
  endFrame: number
  assetId: string
  category: string
  categoryShort: string
  origin: IntervalOrigin
  /** 保留原空镜：不替换，写回时整段跳过。 */
  kept: boolean
  /** 素材从第几帧开始放（**素材原生帧**，和出片 trim=start_frame 一致）。 */
  srcInFrame: number
  /** 素材自己的帧率；null = meta 还没拿到。 */
  srcFps: number | null
  /** 素材总帧数（素材原生帧）；手动选过素材才有，用来提示循环。 */
  frames: number | null
}

export const MIN_INTERVAL_FRAMES = 8
const SNAP_DISTANCE_FRAMES = 4

let intervalSeq = 0

export function makeIntervalId(): string {
  intervalSeq += 1
  return `it_${Date.now().toString(36)}_${intervalSeq}`
}

function originOf(value: unknown): IntervalOrigin {
  // 写回接口只认 ai / manual；adjusted / merged 只在本次编辑会话里用。
  if (value === 'manual') return 'manual'
  return 'ai'
}

export function sortIntervals(intervals: EditorInterval[]): EditorInterval[] {
  return [...intervals].sort((left, right) =>
    left.startFrame - right.startFrame || left.endFrame - right.endFrame)
}

export function sameIntervals(left: EditorInterval[], right: EditorInterval[]): boolean {
  if (left.length !== right.length) return false
  return left.every((row, index) =>
    row.id === right[index].id
    && row.startFrame === right[index].startFrame
    && row.endFrame === right[index].endFrame
    && row.assetId === right[index].assetId
    // 只改素材入点也必须算变化，否则拖完松手不写、撤销也看不出来。
    && row.srcInFrame === right[index].srcInFrame
    && row.kept === right[index].kept)
}

function intervalOfBroll(rows: Broll[]): EditorInterval {
  const first = rows[0]
  return {
    id: makeIntervalId(),
    startFrame: Math.min(...rows.map((row) => row.start_frame)),
    endFrame: Math.max(...rows.map((row) => row.end_frame)),
    assetId: first.asset?.asset_id ?? '',
    category: first.semantics?.category ?? '',
    categoryShort: first.semantics?.category ?? first.semantics?.category_short ?? '',
    origin: originOf(first.semantics?.origin),
    kept: false,
    srcInFrame: Number(first.asset?.src_in_frame ?? 0),
    srcFps: null,
    frames: null,
  }
}

function legacyBrollGroups(brolls: Broll[]): Broll[][] {
  const keyed = new Map<string, Broll[]>()
  for (const broll of brolls) {
    const merged = broll.semantics?.merged_from
    const segment = broll.semantics?.segment_index
    const key = Array.isArray(merged) && merged.length > 1
      ? `m:${merged.join(',')}`
      : `s:${segment ?? broll.id}`
    const rows = keyed.get(key) ?? []
    rows.push(broll)
    keyed.set(key, rows)
  }
  return [...keyed.values()]
}

/** 时间轴里的 brolls → 区间。新接口写的 broll 带 origin，一条就是一个区间；老数据按段号/合并组归组。 */
export function intervalsFromBrolls(timeline: Timeline): EditorInterval[] {
  const brolls = timeline.brolls
  if (brolls.some((broll) => typeof broll.semantics?.origin === 'string')) {
    return sortIntervals(brolls.map((broll) => intervalOfBroll([broll])))
  }
  return sortIntervals(legacyBrollGroups(brolls).map(intervalOfBroll))
}

export function aiIntervals(plan: MatchPlan | null): EditorInterval[] {
  if (!plan) return []
  return plan.segments.map((segment) => ({
    id: makeIntervalId(),
    startFrame: segment.start_frame,
    endFrame: segment.end_frame,
    assetId: segment.pieces?.[0]?.asset_id ?? '',
    category: segment.category,
    categoryShort: segment.category || segment.category_short,
    origin: 'ai',
    kept: false,
    srcInFrame: Number(segment.pieces?.[0]?.src_in_frame ?? 0),
    srcFps: null,
    frames: null,
  }))
}

/** plan 里没有被任何区间覆盖的段 = 保留原空镜的区间（best effort，plan 是 AI 基线）。 */
function withKeptGaps(intervals: EditorInterval[], plan: MatchPlan | null): EditorInterval[] {
  if (!plan) return []
  const kept: EditorInterval[] = []
  for (const segment of plan.segments) {
    const covered = intervals.some(
      (row) => row.startFrame < segment.end_frame && row.endFrame > segment.start_frame,
    )
    if (covered) continue
    kept.push({
      id: makeIntervalId(),
      startFrame: segment.start_frame,
      endFrame: segment.end_frame,
      assetId: segment.pieces?.[0]?.asset_id ?? '',
      category: segment.category,
      categoryShort: segment.category || segment.category_short,
      origin: 'ai',
      kept: true,
      srcInFrame: Number(segment.pieces?.[0]?.src_in_frame ?? 0),
      srcFps: null,
      frames: null,
    })
  }
  return kept
}

/** 当前工程 → 初始区间：优先用时间轴最终结果，plan 只补“保留原空镜”的段。 */
export function intervalsFromProject(
  plan: MatchPlan | null,
  timeline: Timeline | null,
): EditorInterval[] {
  if (!timeline || timeline.brolls.length === 0) return aiIntervals(plan)
  const placed = intervalsFromBrolls(timeline)
  return sortIntervals([...placed, ...withKeptGaps(placed, plan)])
}

/** 镜头切点 + plan 分段边界，拖拽时吸附用。 */
export function snapFramesOf(plan: MatchPlan | null): number[] {
  const marks = new Set<number>([0])
  for (const segment of plan?.segments ?? []) {
    marks.add(segment.start_frame)
    marks.add(segment.end_frame)
  }
  return [...marks].sort((left, right) => left - right)
}

/** 没选素材的区间：写回 payload 会把它丢掉，所以它只能待在本地，UI 必须标"未保存"。 */
export function pendingIntervals(intervals: EditorInterval[]): EditorInterval[] {
  return intervals.filter((row) => !row.kept && !row.assetId)
}

export function hasMissingAssets(intervals: EditorInterval[]): boolean {
  return pendingIntervals(intervals).length > 0
}

export function toPayload(intervals: EditorInterval[]): BrollIntervalInput[] {
  return sortIntervals(intervals)
    .filter((row) => !row.kept && row.assetId && row.endFrame - row.startFrame >= MIN_INTERVAL_FRAMES)
    .map((row) => ({
      start_frame: row.startFrame,
      end_frame: row.endFrame,
      asset_id: row.assetId,
      src_in_frame: row.srcInFrame,
      category: row.category,
      category_short: row.categoryShort || row.category,
      origin: row.origin === 'ai' ? 'ai' : 'manual',
    }))
}

/** 素材 meta 到了就补到区间上（只补 srcFps/frames，不动几何/入点，不进撤销栈）。 */
export function applyIntervalMeta(
  intervals: EditorInterval[],
  meta: Record<string, IntervalMaterialMeta>,
): EditorInterval[] | null {
  let changed = false
  const next = intervals.map((row) => {
    const found = row.assetId ? meta[row.assetId] : undefined
    if (!found || !(found.fps > 0) || !(found.frames > 0)) return row
    if (row.srcFps === found.fps && row.frames === found.frames) return row
    changed = true
    return { ...row, srcFps: found.fps, frames: found.frames }
  })
  return changed ? next : null
}

/** 拖动边界时吸附用的最近切点。 */
export function snapFrameTo(frame: number, candidates: number[]): number {
  let best = frame
  let bestDistance = SNAP_DISTANCE_FRAMES + 1
  for (const candidate of candidates) {
    const gap = Math.abs(candidate - frame)
    if (gap <= SNAP_DISTANCE_FRAMES && gap < bestDistance) {
      best = candidate
      bestDistance = gap
    }
  }
  return best
}
