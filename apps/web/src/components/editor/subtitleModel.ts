/** 字幕草稿的纯换算：比较/改文本/挪起点，以及字幕的拆分、合并、平移、删除、新增。 */

import type { SubtitleLine } from '../../api/types'
import type { DetectedSubtitleLine } from '../../api/clientSubtitles'
import { secToFrames } from '../../lib/format'
import { sameLineAnimation, sameLineHighlights, sameLineHuazi } from './subtitleLineEqual'
import { clampHighlights } from './subtitleHighlights'
import { splitTextAt } from './subtitleTextSplit'

export { splitTextAt } from './subtitleTextSplit'

/** 一条字幕最短帧数：拆分两边、按区间新增都按这个下限。 */
export const MIN_LINE_FRAMES = 6

/** 点选一条字幕时要停到的帧：不要正好停在 [start,end) 的 start 上。
 *  ASS/JASSUB 的时间精度是 10ms，30fps 下 437/30=14.5666 会落到 14.56，
 *  预览会先显示上一条；往后挪 1 帧就能看到被点中的这一条。
 */
export function previewFrameOf(startFrame: number, endFrame: number): number {
  return Math.min(startFrame + 1, Math.max(startFrame, endFrame - 1))
}
/** 新增字幕默认 2 秒；空间不够时夹到邻居/总长。 */
export const NEW_LINE_SEC = 2
const DEFAULT_FPS = 30

/**
 * 同一拍里只执行第一次：多选批量改样式时面板会对每条选中行各调一次写入，
 * 撤销栈要收口成一步（否则一次批量要撤销 N 次）。微任务结束"这一拍"，下一次操作重新计数。
 */
export function oncePerTick(action: () => void): () => void {
  let fired = false
  return () => {
    if (fired) return
    fired = true
    action()
    queueMicrotask(() => {
      fired = false
    })
  }
}

/** 拖字幕块改长短时，动的是哪条边。 */
export type SubtitleLineEdge = 'start' | 'end'

let lineSeq = 0

function uniqueLineId(used: Set<string>): string {
  let id = ''
  do {
    lineSeq += 1
    id = `sub_manual_${lineSeq}`
  } while (used.has(id))
  return id
}

function nextLineId(lines: SubtitleLine[]): string {
  return uniqueLineId(new Set(lines.map((line) => line.id)))
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

/** 左边最近邻居的终点；没有就是 0。 */
function previousLineEnd(lines: SubtitleLine[], line: SubtitleLine): number {
  return lines
    .filter((item) => item.id !== line.id && item.end_frame <= line.start_frame)
    .reduce((max, item) => Math.max(max, item.end_frame), 0)
}

/** 右边最近邻居的起点；没有就用画布末尾。 */
function nextLineStart(lines: SubtitleLine[], line: SubtitleLine, totalFrames: number): number {
  return lines
    .filter((item) => item.id !== line.id && item.start_frame >= line.end_frame)
    .reduce((min, item) => Math.min(min, item.start_frame), totalFrames)
}

export function linesEqual(left: SubtitleLine[], right: SubtitleLine[]): boolean {
  if (left.length !== right.length) return false
  return left.every((line, index) => {
    const other = right[index]
    return (
      line.id === other.id &&
      line.text === other.text &&
      line.start_frame === other.start_frame &&
      line.end_frame === other.end_frame &&
      sameLineAnimation(line, other) &&
      sameLineHuazi(line, other) &&
      sameLineHighlights(line, other) &&
      sameLineOverride(line, other)
    )
  })
}

/** 两行的逐行样式覆盖（量测出来的 / 用户手调的）一样吗。 */
function sameLineOverride(left: SubtitleLine, right: SubtitleLine): boolean {
  return (
    JSON.stringify(left.style_override ?? null) === JSON.stringify(right.style_override ?? null) &&
    JSON.stringify(left.pos_override ?? null) === JSON.stringify(right.pos_override ?? null) &&
    (left.color ?? '') === (right.color ?? '') &&
    (left.outline_color ?? '') === (right.outline_color ?? '')
  )
}

/** 两行的动画设置一样吗（没写 = 不加动画）。 */
export { sameLineAnimation, sameLineHighlights, sameLineHuazi } from './subtitleLineEqual'

export function countEditedLines(saved: SubtitleLine[], draft: SubtitleLine[]): number {
  const savedById = new Map(saved.map((line) => [line.id, line]))
  return draft.filter((line) => {
    const before = savedById.get(line.id)
    if (!before) return true
    return (
      before.text !== line.text ||
      before.start_frame !== line.start_frame ||
      before.end_frame !== line.end_frame ||
      !sameLineAnimation(before, line) ||
      !sameLineHuazi(before, line) ||
      !sameLineHighlights(before, line)
    )
  }).length
}

export function setLineText(lines: SubtitleLine[], lineId: string, text: string): SubtitleLine[] {
  return lines.map((line) => (line.id === lineId
    ? { ...line, text, highlight: clampHighlights(line.highlight, text.length) }
    : line))
}

/**
 * 只挪起点、不动终点：起点夹在「上一条终点 ~ 本条终点-6 帧」之间。
 * 被邻居挡住就是贴住；真的没变化返回 null（不进撤销栈）。
 */
export function nudgeLineStart(
  lines: SubtitleLine[],
  fps: number,
  lineId: string,
  deltaSec: number,
): SubtitleLine[] | null {
  const line = lines.find((item) => item.id === lineId)
  if (!line) return null
  const deltaFrames = Math.round(secToFrames(deltaSec, fps))
  const start = clamp(
    line.start_frame + deltaFrames,
    previousLineEnd(lines, line),
    line.end_frame - MIN_LINE_FRAMES,
  )
  if (start === line.start_frame) return null
  return lines.map((item) => (item.id === lineId ? { ...item, start_frame: start } : item))
}

/** 光标处拆一条：文本按光标比例切，时间按切完两段字数分；两边都不许短于 MIN_LINE_FRAMES。 */
export function splitLineAtRatio(
  lines: SubtitleLine[],
  lineId: string,
  ratio: number,
): SubtitleLine[] | null {
  const line = lines.find((item) => item.id === lineId)
  if (!line || !(ratio > 0 && ratio < 1)) return null
  const [leftText, rightText] = splitTextAt(line.text, ratio)
  if (!leftText || !rightText) return null
  const duration = line.end_frame - line.start_frame
  if (duration < MIN_LINE_FRAMES * 2) return null
  const textRatio = leftText.length / (leftText.length + rightText.length)
  const cut = clamp(
    line.start_frame + Math.round(duration * textRatio),
    line.start_frame + MIN_LINE_FRAMES,
    line.end_frame - MIN_LINE_FRAMES,
  )
  const left: SubtitleLine = { ...line, end_frame: cut, text: leftText }
  const right: SubtitleLine = { ...line, id: nextLineId(lines), start_frame: cut, text: rightText }
  return lines.flatMap((item) => (item.id === lineId ? [left, right] : [item]))
}

/** 和上一条合并：起点取上一条、终点取当前条，中间空档一起吃掉。 */
export function mergeWithPrevious(lines: SubtitleLine[], lineId: string): SubtitleLine[] | null {
  const index = lines.findIndex((item) => item.id === lineId)
  if (index <= 0) return null
  const previous = lines[index - 1]
  const current = lines[index]
  const merged: SubtitleLine = {
    ...previous,
    end_frame: current.end_frame,
    // 不加分隔符：中文合并回原文，接缝位置就是上一条文字长度
    text: previous.text + current.text,
  }
  return lines.flatMap((item) => {
    if (item.id === previous.id) return [merged]
    if (item.id === current.id) return []
    return [item]
  })
}

export function deleteLine(lines: SubtitleLine[], lineId: string): SubtitleLine[] {
  return lines.filter((line) => line.id !== lineId)
}

/** 整条平移时的左右起点边界：最近邻居的边 + 画布两端，防止压到别的字幕上。 */
function shiftBounds(
  line: SubtitleLine,
  lines: SubtitleLine[],
  totalFrames: number,
): { min: number; max: number } {
  const min = previousLineEnd(lines, line)
  const duration = line.end_frame - line.start_frame
  return { min, max: Math.max(min, nextLineStart(lines, line, totalFrames) - duration) }
}

/**
 * 整条字幕平移：夹在画布内，撞到邻居就贴住，贴住后没位移就返回 null（不算一次撤销）。
 * 时长不变，所以只算新的起点。
 */
export function moveLine(
  lines: SubtitleLine[],
  lineId: string,
  deltaFrames: number,
  totalFrames: number,
): SubtitleLine[] | null {
  const line = lines.find((item) => item.id === lineId)
  const delta = Math.round(deltaFrames)
  if (!line || delta === 0) return null
  const limit = totalFrames > 0 ? totalFrames : Math.max(line.end_frame, 0)
  const bounds = shiftBounds(line, lines, limit)
  const start = clamp(line.start_frame + delta, bounds.min, bounds.max)
  if (start === line.start_frame) return null
  const moved: SubtitleLine = {
    ...line,
    start_frame: start,
    end_frame: start + (line.end_frame - line.start_frame),
  }
  return lines.map((item) => (item.id === lineId ? moved : item))
}

/**
 * 拖字幕块左/右边改长短：
 * 起点夹在「左邻终点 ~ 本条终点-6」，终点夹在「本条起点+6 ~ 右邻起点」，最后再夹画布。
 * 夹完没有实际变化、或剩余不足 6 帧就不提交（返回 null）。
 */
export function resizeLine(
  lines: SubtitleLine[],
  lineId: string,
  edge: SubtitleLineEdge,
  frame: number,
  totalFrames: number,
): SubtitleLine[] | null {
  const line = lines.find((item) => item.id === lineId)
  if (!line) return null
  const limit = totalFrames > 0 ? totalFrames : Math.max(line.end_frame, 0)
  const target = Math.round(frame)
  const start = edge === 'start'
    ? clamp(
      target,
      Math.max(previousLineEnd(lines, line), 0),
      Math.min(line.end_frame - MIN_LINE_FRAMES, limit),
    )
    : line.start_frame
  const end = edge === 'end'
    ? clamp(
      target,
      line.start_frame + MIN_LINE_FRAMES,
      Math.min(nextLineStart(lines, line, limit), limit),
    )
    : line.end_frame
  if (start === line.start_frame && end === line.end_frame) return null
  if (end - start < MIN_LINE_FRAMES) return null
  const resized: SubtitleLine = { ...line, start_frame: start, end_frame: end }
  return lines.map((item) => (item.id === lineId ? resized : item))
}

/** 在播放头新增一条 2 秒字幕：避开前一条、夹在下一条开始/总长之前。 */
export function addLine(
  lines: SubtitleLine[],
  startFrame: number,
  totalFrames: number,
  fps: number = DEFAULT_FPS,
): SubtitleLine[] | null {
  const rounded = Math.max(0, Math.round(startFrame))
  const previousEnd = lines
    .filter((line) => line.start_frame <= rounded)
    .reduce((max, line) => Math.max(max, line.end_frame), 0)
  const start = Math.max(rounded, previousEnd)
  const next = lines
    .filter((line) => line.start_frame >= start)
    .sort((left, right) => left.start_frame - right.start_frame)[0]
  const limit = Math.min(
    totalFrames > 0 ? totalFrames : Number.MAX_SAFE_INTEGER,
    next ? next.start_frame : Number.MAX_SAFE_INTEGER,
  )
  const room = limit - start
  if (!Number.isFinite(limit) || room < 1) return null
  const frames = Math.max(1, Math.min(Math.round(secToFrames(NEW_LINE_SEC, fps)), room))
  const created: SubtitleLine = {
    id: nextLineId(lines),
    start_frame: start,
    end_frame: start + frames,
    text: '',
  }
  return [...lines, created].sort((left, right) => left.start_frame - right.start_frame)
}

/**
 * 按给定帧区间新增一条空白字幕（时间轴空白处拖出来的）。
 * 区间会先夹到画布内；短于 MIN_LINE_FRAMES 或和已有字幕重叠就不新增，返回 null。
 */
export function addLineRange(
  lines: SubtitleLine[],
  startFrame: number,
  endFrame: number,
  totalFrames: number,
): SubtitleLine[] | null {
  const limit = totalFrames > 0 ? totalFrames : Math.max(Math.round(endFrame), 0)
  const start = clamp(Math.round(startFrame), 0, limit)
  const end = clamp(Math.round(endFrame), start, limit)
  if (end - start < MIN_LINE_FRAMES) return null
  const overlapped = lines.some((line) => start < line.end_frame && line.start_frame < end)
  if (overlapped) return null
  const created: SubtitleLine = { id: nextLineId(lines), start_frame: start, end_frame: end, text: '' }
  return [...lines, created].sort((left, right) => left.start_frame - right.start_frame)
}

/**
 * 「识别当前空镜段字幕」的结果并进草稿：只替换与这段区间有交集的旧行，块外行原样保留；
 * 新行领 sub_manual_N id、不写逐行样式（用工程样式）。识别结果为空返回 null（什么都不改）。
 */
export function mergeDetectedLines(
  lines: SubtitleLine[],
  startFrame: number,
  endFrame: number,
  detected: DetectedSubtitleLine[],
  totalFrames: number,
): SubtitleLine[] | null {
  const limit = totalFrames > 0 ? totalFrames : Number.MAX_SAFE_INTEGER
  const start = clamp(Math.round(startFrame), 0, limit)
  const end = clamp(Math.round(endFrame), start, limit)
  const created = detected
    .map((row) => ({
      start_frame: clamp(Math.round(row.start_frame), start, end),
      end_frame: clamp(Math.round(row.end_frame), start, end),
      text: row.text.trim(),
    }))
    .filter((row) => row.end_frame - row.start_frame >= MIN_LINE_FRAMES && row.text !== '')
  if (created.length === 0) return null
  const outside = lines.filter((line) => !(line.start_frame < end && start < line.end_frame))
  const used = new Set(outside.map((line) => line.id))
  const merged: SubtitleLine[] = created.map((row) => {
    const id = uniqueLineId(used)
    used.add(id)
    return { id, start_frame: row.start_frame, end_frame: row.end_frame, text: row.text }
  })
  return [...outside, ...merged].sort((left, right) =>
    left.start_frame - right.start_frame || left.end_frame - right.end_frame)
}
