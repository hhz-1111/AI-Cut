/** 后台任务轮询。分析页/自动出片页都走这里，不各自写一套 setInterval。 */

import { getJob } from '../api/client'
import type { JobState } from '../api/types'
import { wait } from './async'

export const ANALYZE_STEPS = ['检测镜头', '读口播', '识别项目', '打标签', '配素材'] as const

export type AnalyzeStep = (typeof ANALYZE_STEPS)[number]

/** 后端会发的进度 message。先匹配最具体的词，别让"空镜"里的"镜"抢了。 */
const STEP_RULES: Array<{ index: number; keywords: string[] }> = [
  { index: 4, keywords: ['配镜', '画像', '准备素材'] },
  { index: 3, keywords: ['标签', '思路', '分类'] },
  { index: 2, keywords: ['项目'] },
  { index: 1, keywords: ['口播', '字幕'] },
  { index: 0, keywords: ['检测', '镜头'] },
]

export function stepIndexOfMessage(message: string): number {
  const rule = STEP_RULES.find((item) => item.keywords.some((word) => message.includes(word)))
  return rule ? rule.index : -1
}

function abortError(): DOMException {
  return new DOMException('轮询已取消', 'AbortError')
}

export interface PollJobOptions {
  onUpdate?: (job: JobState) => void
  intervalMs?: number
  signal?: AbortSignal
}

export async function pollJob(jobId: string, options: PollJobOptions = {}): Promise<JobState> {
  const { onUpdate, intervalMs = 1200, signal } = options
  while (true) {
    if (signal?.aborted) throw abortError()
    const job = await getJob(jobId)
    onUpdate?.(job)
    if (job.status !== 'running') return job
    await wait(intervalMs, signal, '轮询已取消')
  }
}
