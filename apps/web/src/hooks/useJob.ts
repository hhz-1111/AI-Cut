import { useCallback, useEffect, useRef, useState } from 'react'
import type { JobState } from '../api/types'
import { describeError } from '../lib/errors'
import { pollJob } from '../lib/job'

export interface UseJobResult {
  job: JobState | null
  running: boolean
  error: string
  /** 开始盯一个新任务。重复调用会先取消上一个，返回 null 表示被取消。 */
  watch: (jobId: string) => Promise<JobState | null>
}

export function useJob(): UseJobResult {
  const [job, setJob] = useState<JobState | null>(null)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const abortRef = useRef<AbortController | null>(null)

  const watch = useCallback(async (jobId: string) => {
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setRunning(true)
    setError('')
    try {
      const result = await pollJob(jobId, { onUpdate: setJob, signal: controller.signal })
      if (result.status === 'failed') setError(result.error || '任务失败了')
      return result
    } catch (exc) {
      if (!controller.signal.aborted) setError(describeError(exc))
      return null
    } finally {
      if (abortRef.current === controller) setRunning(false)
    }
  }, [])

  useEffect(() => () => abortRef.current?.abort(), [])

  return { job, running, error, watch }
}
