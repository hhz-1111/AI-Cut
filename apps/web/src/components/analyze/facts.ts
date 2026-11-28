/** 分析页要显示的数字和文字：缓存新不新鲜、时间条怎么切、统计怎么算。 */

import type { MatchPlan, Timeline } from '../../api/types'
import { formatDuration, framesToSec, parseFps } from '../../lib/format'
import { loadPlan, type StoredPlan } from '../../lib/storage'

const PLAN_TTL_MS = 6 * 60 * 60 * 1000

/** 本页存的方案只在 6 小时内算数；过期就让用户重新分析，不拿旧结果糊弄。 */
export function loadFreshPlan(projectId: string): StoredPlan | null {
  const stored = loadPlan(projectId)
  if (!stored) return null
  const savedAt = Date.parse(stored.savedAt)
  if (!Number.isFinite(savedAt) || Date.now() - savedAt > PLAN_TTL_MS) return null
  return stored
}

/** 后端 `api/match_inputs.py` 里「没读到画面字幕」那句的原话。 */
const NO_SCRIPT_ERROR = '没读到画面字幕'

/** 这次失败是不是「没读到画面字幕」：是的话给用户一条自己动手加空镜的路，别停在失败页。 */
export function isNoScriptError(message: string): boolean {
  return message.includes(NO_SCRIPT_ERROR)
}

/** 分析失败时的空方案：让「空镜切分结果 0 段 + 两张选择卡」这套页面能复用同一份组件。 */
export function emptyPlanOf(timeline: Timeline): MatchPlan {
  const frames = timeline.duration_frames ?? 0
  return {
    project: '',
    total_frames: frames,
    fps: parseFps(timeline.fps),
    total_sec: framesToSec(frames, timeline.fps),
    segments: [],
    elapsed_sec: 0,
  }
}

/** asset_id 是"项目/分类/名字"，界面上只显示文件名。 */
export function sourceFilename(timeline: Timeline): string {
  const assetId = String(timeline.base?.asset_id ?? '')
  if (!assetId) return ''
  const name = assetId.split('/').pop() ?? assetId
  return /\.[a-z0-9]{2,5}$/i.test(name) ? name : `${name}.mp4`
}

function formatFps(fps: number | string): string {
  const value = parseFps(fps)
  return Number.isInteger(value) ? String(value) : value.toFixed(2)
}

export interface ProjectChips {
  size: string
  fps: string
  duration: string
  frames: string
}

export function projectChips(timeline: Timeline): ProjectChips {
  const canvas = timeline.canvas ?? { w: 0, h: 0 }
  const frames = timeline.duration_frames ?? 0
  return {
    size: `${canvas.w ?? 0} × ${canvas.h ?? 0}`,
    fps: formatFps(timeline.fps),
    duration: formatDuration(framesToSec(frames, timeline.fps)),
    frames: `${frames} 帧`,
  }
}

export interface TimelineBlock {
  kind: 'talk' | 'broll'
  startSec: number
  endSec: number
  label?: string
  thumbAssetId?: string
  segmentIndex?: number
}

const MIN_BLOCK_SEC = 0.05

/** 把"口播 + 空镜段"拼成一条按真实时长比例的画法。 */
export function timelineBlocks(plan: MatchPlan): TimelineBlock[] {
  const blocks: TimelineBlock[] = []
  let cursor = 0

  const pushGap = (until: number) => {
    if (until - cursor < MIN_BLOCK_SEC) return
    blocks.push({ kind: 'talk', startSec: cursor, endSec: until })
    cursor = until
  }

  for (const [index, segment] of plan.segments.entries()) {
    pushGap(segment.start_sec)
    blocks.push({
      kind: 'broll',
      startSec: segment.start_sec,
      endSec: segment.end_sec,
      label: segment.category || segment.category_short,
      thumbAssetId: segment.pieces[0]?.asset_id,
      segmentIndex: index,
    })
    cursor = segment.end_sec
  }
  pushGap(plan.total_sec)
  return blocks.filter((block) => block.endSec - block.startSec > 0.01)
}

export interface PlanStats {
  segmentCount: number
  totalSec: number
  replacementSec: number
  ratioPercent: number
}

export interface SliceStats {
  sourceCount: number
  segmentCount: number
  avgLines: number
  maxLines: number
}

/** 「原片 N 段空镜区间 → 切成 M 段」的统计；旧计划没有 source_intervals/lines 就返回 null。 */
export function sliceStats(plan: MatchPlan): SliceStats | null {
  const sources = plan.source_intervals ?? []
  if (sources.length === 0) return null
  const counts = plan.segments
    .map((segment) => segment.lines)
    .filter((value): value is number => typeof value === 'number' && value > 0)
  if (counts.length === 0) return null
  const total = counts.reduce((sum, value) => sum + value, 0)
  return {
    sourceCount: sources.length,
    segmentCount: plan.segments.length,
    avgLines: Math.round((total / counts.length) * 10) / 10,
    maxLines: Math.max(...counts),
  }
}

export function planStats(plan: MatchPlan): PlanStats {
  const replacementSec = plan.segments.reduce((sum, item) => sum + item.duration_sec, 0)
  const ratioPercent =
    plan.total_sec > 0 ? Math.round((replacementSec / plan.total_sec) * 100) : 0
  return {
    segmentCount: plan.segments.length,
    totalSec: plan.total_sec,
    replacementSec,
    ratioPercent,
  }
}

export function analysisElapsedText(plan: MatchPlan): string {
  if (plan.cached) return '这次直接命中了缓存，没有重跑模型'
  const seconds = Math.round(plan.elapsed_sec)
  if (seconds < 60) return `分析耗时 ${seconds} 秒 · 这次没有调用缓存`
  return `分析耗时 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒 · 这次没有调用缓存`
}

/** "手机跟练 ×2、痛点 ×2、利益点 ×2…" —— 选择卡上告诉用户配了哪些分类。 */
export function categorySummary(plan: MatchPlan): string {
  const counts = new Map<string, number>()
  for (const segment of plan.segments) {
    const name = segment.category || segment.category_short || '空镜'
    counts.set(name, (counts.get(name) ?? 0) + 1)
  }
  const sample = [...counts.entries()]
    .slice(0, 3)
    .map(([name, count]) => `${name} ×${count}`)
  const rest = counts.size > 3 ? '…' : ''
  return `${sample.join('、')}${rest}`
}
