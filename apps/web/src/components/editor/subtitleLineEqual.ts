/** 两行字幕"听起来一样吗"的比较：动画 + 花字。
 *
 * 单独放是因为这些比较被脏检查和已改条数共用，塞在 `subtitleModel` 里会把它顶过 300 行。
 */

import type { SubtitleLine } from '../../api/types'

/** 两行的动画设置一样吗（没写 = 不加动画）。 */
export function sameLineAnimation(left: SubtitleLine, right: SubtitleLine): boolean {
  const a = left.animation ?? { preset: 'none' }
  const b = right.animation ?? { preset: 'none' }
  return a.preset === b.preset && (a.frames ?? null) === (b.frames ?? null)
}

/** 两行的花字一样吗（没写 = 普通字幕）。 */
export function sameLineHuazi(left: SubtitleLine, right: SubtitleLine): boolean {
  return (left.huazi?.style ?? '') === (right.huazi?.style ?? '')
}

/** 两行的逐字颜色/描边一样吗。 */
export function sameLineHighlights(left: SubtitleLine, right: SubtitleLine): boolean {
  return JSON.stringify(left.highlight ?? []) === JSON.stringify(right.highlight ?? [])
}
