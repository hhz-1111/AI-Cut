/** 区间编辑操作：拖边界、拆分、合并、保留/恢复、换素材、新增、恢复 AI。全部是纯函数。 */

import type { MatchPlan, MaterialItem } from '../../api/types'
import { parseFps } from '../../lib/format'
import {
  MIN_INTERVAL_FRAMES, aiIntervals, makeIntervalId, snapFrameTo, sortIntervals,
  type EditorInterval,
} from './intervalModel'
import { materialFramesOf } from './sourceTime'

export interface BoundaryOptions {
  durationFrames: number
  /** 镜头切点 / plan 分段边界，拖动时吸附。 */
  snapFrames: number[]
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

/** 拖动边界时只改本地：按帧、最短 8 帧、不越过相邻区间、靠近切点吸附。 */
export function previewBoundary(
  intervals: EditorInterval[],
  index: number,
  side: 'start' | 'end',
  frame: number,
  options: BoundaryOptions,
): EditorInterval[] {
  const row = intervals[index]
  if (!row) return intervals
  const prevEnd = intervals[index - 1]?.endFrame ?? 0
  const nextStart = intervals[index + 1]?.startFrame ?? options.durationFrames
  const target = snapFrameTo(Math.round(frame), options.snapFrames)
  const next = intervals.map((item) => ({ ...item }))
  if (side === 'start') {
    next[index].startFrame = clamp(target, prevEnd, row.endFrame - MIN_INTERVAL_FRAMES)
  } else {
    next[index].endFrame = clamp(target, row.startFrame + MIN_INTERVAL_FRAMES, nextStart)
  }
  return next
}

export function canSplitAt(
  row: { startFrame: number; endFrame: number; kept: boolean },
  frame: number,
): boolean {
  if (row.kept) return false
  const cut = Math.round(frame)
  return cut - row.startFrame >= MIN_INTERVAL_FRAMES && row.endFrame - cut >= MIN_INTERVAL_FRAMES
}

export function splitInterval(
  intervals: EditorInterval[],
  index: number,
  frame: number,
  projectFps: number,
): EditorInterval[] | null {
  const row = intervals[index]
  if (!row || !canSplitAt(row, frame)) return null
  const cut = Math.round(frame)
  const left: EditorInterval = { ...row, endFrame: cut, origin: 'adjusted' }
  const right: EditorInterval = {
    ...row, id: makeIntervalId(), startFrame: cut, origin: 'adjusted',
  }
  // 拆开后右段继续用素材的后面一段，不能两半都从同一个入点播。
  // srcFps 未知（meta 没到）时只能先保持同一入点，等 meta 到了也补不回来——记录在报告里。
  if (row.srcFps && row.srcFps > 0) {
    right.srcInFrame = row.srcInFrame
      + materialFramesOf(cut - row.startFrame, projectFps, row.srcFps)
  }
  return sortIntervals([...intervals.filter((_, cursor) => cursor !== index), left, right])
}

export function canMergeNext(intervals: EditorInterval[], index: number): boolean {
  const current = intervals[index]
  const next = intervals[index + 1]
  if (!current || !next) return false
  return !current.kept && !next.kept && current.endFrame === next.startFrame
}

function longerOf(left: EditorInterval, right: EditorInterval): EditorInterval {
  return left.endFrame - left.startFrame >= right.endFrame - right.startFrame ? left : right
}

/** 合并两段：默认保留较长那段的素材/分类。 */
export function mergeNextInterval(
  intervals: EditorInterval[],
  index: number,
): EditorInterval[] | null {
  if (!canMergeNext(intervals, index)) return null
  const current = intervals[index]
  const next = intervals[index + 1]
  const source = longerOf(current, next)
  const merged: EditorInterval = {
    ...source,
    id: makeIntervalId(),
    startFrame: current.startFrame,
    endFrame: next.endFrame,
    origin: 'merged',
    kept: false,
  }
  const rest = intervals.filter((_, cursor) => cursor !== index && cursor !== index + 1)
  return sortIntervals([...rest, merged])
}

/** 整段平移：两端一起动，夹在邻居和总长之间。纯函数，预览和方向键微调共用。 */
export function moveIntervalBy(
  intervals: EditorInterval[],
  index: number,
  deltaFrames: number,
  durationFrames: number,
): EditorInterval[] {
  const row = intervals[index]
  if (!row) return intervals
  const length = row.endFrame - row.startFrame
  const prevEnd = intervals[index - 1]?.endFrame ?? 0
  const nextStart = intervals[index + 1]?.startFrame ?? durationFrames
  const minStart = Math.max(0, prevEnd)
  const maxStart = Math.min(durationFrames - length, nextStart - length)
  if (maxStart < minStart) return intervals
  const start = Math.min(Math.max(row.startFrame + Math.round(deltaFrames), minStart), maxStart)
  if (start === row.startFrame) return intervals
  return intervals.map((item, cursor) =>
    cursor === index ? { ...item, startFrame: start, endFrame: start + length } : item)
}

export function keepInterval(intervals: EditorInterval[], index: number): EditorInterval[] {
  return intervals.map((row, cursor) => (cursor === index ? { ...row, kept: true } : row))
}
export function unkeepInterval(intervals: EditorInterval[], index: number): EditorInterval[] {
  return intervals.map((row, cursor) => (cursor === index ? { ...row, kept: false } : row))
}

/** 删除一段区间；下标不合法返回原数组。 */
export function removeInterval(intervals: EditorInterval[], index: number): EditorInterval[] {
  if (!intervals[index]) return intervals
  return intervals.filter((_, cursor) => cursor !== index)
}

export function setIntervalAsset(
  intervals: EditorInterval[],
  index: number,
  material: MaterialItem,
): EditorInterval[] {
  return intervals.map((row, cursor) => {
    if (cursor !== index) return row
    const fps = parseFps(material.fps)
    return {
      ...row,
      assetId: material.asset_id,
      category: material.category,
      categoryShort: material.category || material.category_short,
      frames: material.frames,
      srcFps: fps > 0 ? fps : null,
      // 换素材 = 用这条素材：入点回到素材开头。
      srcInFrame: 0,
      kept: false,
      origin: row.origin === 'manual' ? 'manual' : 'adjusted',
    }
  })
}

/** 重选时段：只改素材入点，几何/素材/字幕都不动；调用方负责一次撤销。 */
export function setIntervalSourceIn(
  intervals: EditorInterval[],
  index: number,
  srcInFrame: number,
): EditorInterval[] | null {
  const row = intervals[index]
  if (!row) return null
  const next = Math.max(0, Math.round(srcInFrame))
  if (next === row.srcInFrame) return null
  return intervals.map((item, cursor) =>
    cursor === index ? { ...item, srcInFrame: next } : item)
}

export function addInterval(
  intervals: EditorInterval[],
  startFrame: number,
  endFrame: number,
): EditorInterval[] | null {
  const start = Math.round(startFrame)
  const end = Math.round(endFrame)
  if (end - start < MIN_INTERVAL_FRAMES) return null
  if (intervals.some((row) => start < row.endFrame && end > row.startFrame)) return null
  const created: EditorInterval = {
    id: makeIntervalId(),
    startFrame: start,
    endFrame: end,
    assetId: '',
    category: '',
    categoryShort: '',
    origin: 'manual',
    kept: false,
    srcInFrame: 0,
    srcFps: null,
    frames: null,
  }
  return sortIntervals([...intervals, created])
}

/** 这一段恢复 AI 的原始起止/素材；用重叠最多的 AI 区间，并夹在邻居之间。 */
export function restoreIntervalAi(
  intervals: EditorInterval[],
  index: number,
  plan: MatchPlan | null,
): EditorInterval[] {
  const row = intervals[index]
  if (!row || !plan) return intervals
  const matches = aiIntervals(plan)
    .map((candidate) => ({
      candidate,
      overlap: Math.min(candidate.endFrame, row.endFrame)
        - Math.max(candidate.startFrame, row.startFrame),
    }))
    .filter((item) => item.overlap > 0)
    .sort((left, right) => right.overlap - left.overlap)
  if (matches.length === 0) return intervals
  const ai = matches[0].candidate
  const prevEnd = intervals[index - 1]?.endFrame ?? 0
  const nextStart = intervals[index + 1]?.startFrame ?? Number.MAX_SAFE_INTEGER
  const start = Math.max(ai.startFrame, prevEnd)
  const end = Math.min(ai.endFrame, nextStart)
  if (end - start < MIN_INTERVAL_FRAMES) return intervals
  const restored: EditorInterval = {
    ...row,
    startFrame: start,
    endFrame: end,
    assetId: ai.assetId,
    category: ai.category,
    categoryShort: ai.categoryShort,
    // 恢复 AI：素材和入点都回到 AI 方案那一条；fps/总帧数等 meta 补。
    srcInFrame: ai.srcInFrame,
    srcFps: null,
    frames: null,
    origin: 'ai',
    kept: false,
  }
  return intervals.map((item, cursor) => (cursor === index ? restored : item))
}
