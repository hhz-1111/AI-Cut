/** 逐字样式范围：应用预设/花字/描边、清除、改字后夹住下标。 */

import type { SubtitleHighlight } from '../../api/types'
import type { SubtitlePreset } from '../../lib/subtitlePresets'
import type { TextRange } from './SubtitleTextEditor'

/** 往一段字符上盖样式；和已有范围完全重合时合并（不丢另一个维度）。 */
export function applyHighlight(highlights: SubtitleHighlight[], range: TextRange,
                               patch: Partial<SubtitleHighlight>): SubtitleHighlight[] {
  const exact = highlights.find((item) => item.start === range.start && item.end === range.end)
  const kept = highlights.filter((item) => item.end <= range.start || item.start >= range.end)
  const merged: SubtitleHighlight = {
    ...(exact ?? {}), ...patch, start: range.start, end: range.end,
  }
  return [...kept, stripEmpty(merged)].sort((left, right) => left.start - right.start)
}

export function applyPreset(highlights: SubtitleHighlight[], range: TextRange,
                            preset: SubtitlePreset): SubtitleHighlight[] {
  return applyHighlight(highlights, range,
    { color: preset.color, outline_color: preset.outline_color })
}

/** 给选中的几个字套花字；styleId 为空 = 取消这几个字的花字。 */
export function applyRangeHuazi(highlights: SubtitleHighlight[], range: TextRange,
                                styleId: string): SubtitleHighlight[] {
  if (!styleId) {
    const kept = highlights.flatMap((item) => {
      if (item.end <= range.start || item.start >= range.end) return [item]
      const { huazi: _drop, ...rest } = item
      return stripEmpty(rest)
    })
    return kept.sort((left, right) => left.start - right.start)
  }
  return applyHighlight(highlights, range, { huazi: { style: styleId } })
}

export function rangeHuaziOf(highlights: SubtitleHighlight[] | undefined,
                             range: TextRange | null): string {
  if (!range) return ''
  const hit = (highlights ?? []).find(
    (item) => item.start <= range.start && item.end >= range.end && item.huazi)
  return hit?.huazi?.style ?? ''
}

export function clearRange(highlights: SubtitleHighlight[], range: TextRange): SubtitleHighlight[] {
  return highlights.filter((item) => item.end <= range.start || item.start >= range.end)
}

export function clampHighlights(highlights: SubtitleHighlight[] | undefined,
                                length: number): SubtitleHighlight[] {
  return (highlights ?? [])
    .map((item) => ({ ...item, start: Math.max(0, item.start), end: Math.min(length, item.end) }))
    .filter((item) => item.end > item.start)
}

function stripEmpty(item: SubtitleHighlight): SubtitleHighlight {
  const { start, end, color, outline_color, huazi, size_pct } = item
  const next: SubtitleHighlight = { start, end }
  if (color) next.color = color
  if (outline_color) next.outline_color = outline_color
  if (huazi?.style) next.huazi = huazi
  if (typeof size_pct === 'number') next.size_pct = size_pct
  return next
}
