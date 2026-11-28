/**
 * 「时间轴里的空镜」和「最新分析方案」是不是同一份。纯函数，自动出片和手动精修共用。
 *
 * 为什么不能只比方案段数：apply-plan 会把一个段拆成多个 pieces（每条 broll 带同一个
 * segment_index），手动改过的时间轴又是一条 broll 一个区间。所以先把时间轴按段归组再比。
 * 起止帧允许差 1 帧（apply-plan/拖拽都可能有一帧误差），素材要完全一样。
 */

import type { Broll, MatchPlan, Timeline } from '../../api/types'

export interface PlanSlice {
  startFrame: number
  endFrame: number
  assetId: string
}

/** 起止帧差 1 帧以内算同一边界；再多就说明方案真的变了。 */
export const RANGE_TOLERANCE_FRAMES = 1

function assetOf(broll: Broll): string {
  const assetId = broll.asset?.asset_id
  return typeof assetId === 'string' ? assetId : ''
}

/** 方案的每一段：起止帧 + 首片素材（apply-plan 采纳后时间轴第一条 broll 也是这个素材）。 */
export function planSlices(plan: MatchPlan | null): PlanSlice[] {
  return (plan?.segments ?? []).map((segment) => ({
    startFrame: segment.start_frame,
    endFrame: segment.end_frame,
    assetId: segment.pieces[0]?.asset_id ?? '',
  }))
}

/** 时间轴 brolls 按 segment_index 归段；没有段号的（手动区间/an interval 一条）就一条一段。 */
function brollGroups(brolls: Broll[]): Broll[][] {
  const indexes = brolls.map((broll) => broll.semantics?.segment_index)
  const allNumbered = indexes.every((index) => typeof index === 'number')
  if (!allNumbered) return brolls.map((broll) => [broll])
  const groups = new Map<number, Broll[]>()
  for (let cursor = 0; cursor < brolls.length; cursor += 1) {
    const key = indexes[cursor] as number
    const rows = groups.get(key) ?? []
    rows.push(brolls[cursor])
    groups.set(key, rows)
  }
  return [...groups.values()]
}

/** 时间轴里的区间列表：顺序按数组原顺序（顺序不同要算不一致）。 */
export function timelineSlices(timeline: Timeline | null): PlanSlice[] {
  return brollGroups(timeline?.brolls ?? []).map((rows) => {
    const ordered = [...rows].sort((left, right) => left.start_frame - right.start_frame)
    return {
      startFrame: ordered[0].start_frame,
      endFrame: Math.max(...ordered.map((row) => row.end_frame)),
      assetId: assetOf(ordered[0]),
    }
  })
}

export function slicesMatch(expected: PlanSlice[], actual: PlanSlice[]): boolean {
  if (expected.length !== actual.length) return false
  return expected.every((item, index) => {
    const other = actual[index]
    return Math.abs(item.startFrame - other.startFrame) <= RANGE_TOLERANCE_FRAMES
      && Math.abs(item.endFrame - other.endFrame) <= RANGE_TOLERANCE_FRAMES
      && item.assetId === other.assetId
  })
}

/** 时间轴是不是最新方案采纳后的样子；没有方案/没有时间轴都算不一致。 */
export function planMatchesTimeline(plan: MatchPlan | null, timeline: Timeline | null): boolean {
  if (!plan || !timeline) return false
  return slicesMatch(planSlices(plan), timelineSlices(timeline))
}
