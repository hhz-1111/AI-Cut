/** 素材卡片、分类栏、详情弹窗共用的格式化。集中一处，免得各组件各写一套。 */

import type { MaterialItem, MaterialSort } from '../../api/types'
import { formatDuration, formatRelativeTime } from '../../lib/format'

export const SORT_OPTIONS: Array<{ value: MaterialSort; label: string }> = [
  { value: 'added', label: '添加时间（新→旧）' },
  { value: 'added_asc', label: '添加时间（旧→新）' },
  { value: 'name', label: '名称（A→Z）' },
  { value: 'name_desc', label: '名称（Z→A）' },
  { value: 'duration', label: '时长（短→长）' },
  { value: 'recommended', label: '用得少' },
]

export const SORT_LABELS: Record<MaterialSort, string> = {
  added: '添加时间（新→旧）',
  added_asc: '添加时间（旧→新）',
  name: '名称（A→Z）',
  name_desc: '名称（Z→A）',
  duration: '时长（短→长）',
  used: '用得最多',
  recommended: '用得少',
}

const RAIL_DOT_COLORS = [
  '#8b9bd1',
  '#d98d7a',
  '#c99a5b',
  '#6fae8c',
  '#9d8ac1',
  '#6aa3b8',
  '#c1a5c9',
  '#a9b0bd',
]

export function railDotColor(index: number): string {
  return RAIL_DOT_COLORS[index % RAIL_DOT_COLORS.length]
}

export function durationText(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '—'
  return sec >= 60 ? formatDuration(sec) : `${sec.toFixed(1)}s`
}

export function resolutionText(item: MaterialItem): string {
  return `${item.width}×${item.height}`
}

export function categoryText(item: MaterialItem): string {
  // 不再有短名：优先显示完整分类名；老数据没 category 时才退回历史短名字段
  return item.category || item.category_short || '未分类'
}

export function addedText(item: MaterialItem): string {
  return formatRelativeTime(item.added_at) || '时间未知'
}

export function uploadedText(item: MaterialItem): string {
  return formatRelativeTime(item.uploaded_at) || '时间未知'
}

export function usedText(item: MaterialItem): string {
  if (item.used_count <= 0) return '还没被用过'
  return `被用过 ${item.used_count} 次`
}
