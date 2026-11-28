/** 面板显示用的"这一行实际生效样式"：全局 + 手调覆盖（量出来的覆盖预览里本来就隐藏）。 */

import type { SubtitleLine, SubtitleStyleSpec } from '../../api/types'

const OVERRIDE_KEYS = [
  'font', 'size_pct', 'bold', 'color', 'outline_color', 'outline_pct',
  'shadow_pct', 'position_x', 'position_y', 'width_scale',
  'letter_spacing_pct', 'line_spacing_pct', 'box_enabled', 'box_color',
  'box_alpha', 'box_radius_pct',
] as const

export function effectiveStyle(style: SubtitleStyleSpec, line: SubtitleLine | null,
                               scope: 'line' | 'all'): SubtitleStyleSpec {
  const override = line?.style_override as Record<string, unknown> | null | undefined
  if (!override || scope !== 'line' || !override._manual) return style
  const patch: Record<string, unknown> = {}
  for (const key of OVERRIDE_KEYS) {
    if (override[key] !== undefined && override[key] !== null) patch[key] = override[key]
  }
  return { ...style, ...patch } as SubtitleStyleSpec
}
