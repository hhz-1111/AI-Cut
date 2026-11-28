/**
 * 数字人工程判定：P2 只在数字人成片工程里开「整轨字幕预览」。
 * 智能换空镜工程 timeline 没有 meta.digital_task_id，判定为假，编辑器行为保持不变。
 */

import type { Timeline } from '../api/types'

/** api/types.ts 的 meta 字段由首页同学补；这里局部断言，两边并行改也能各自 tsc 过。 */
type TimelineWithMeta = { meta?: Record<string, unknown> }

export function isDigitalHumanTimeline(timeline?: Timeline | null): boolean {
  const meta = (timeline as TimelineWithMeta | null | undefined)?.meta
  return typeof meta?.digital_task_id === 'string' && meta.digital_task_id !== ''
}
