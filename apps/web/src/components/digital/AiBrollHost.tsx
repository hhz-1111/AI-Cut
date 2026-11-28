/** 任务卡 → AI 空镜弹窗的桥：避免给整条任务卡传一串回调。 */

import { useEffect, useState } from 'react'

import { AiBrollDialog } from './AiBrollDialog'

export const OPEN_BROLL_EVENT = 'dh:open-broll'

export function openBrollDialog(taskId: string): void {
  window.dispatchEvent(new CustomEvent(OPEN_BROLL_EVENT, { detail: { taskId } }))
}

export function AiBrollHost() {
  const [taskId, setTaskId] = useState('')
  useEffect(() => {
    const match = window.location.hash.match(/[?&]broll=([^&]+)/)
    if (match) setTaskId(decodeURIComponent(match[1]))
    const handler = (event: Event) => {
      const value = String((event as CustomEvent<{ taskId?: string }>).detail?.taskId || '')
      if (value) setTaskId(value)
    }
    window.addEventListener(OPEN_BROLL_EVENT, handler)
    return () => window.removeEventListener(OPEN_BROLL_EVENT, handler)
  }, [])
  return (
    <AiBrollDialog taskId={taskId} open={Boolean(taskId)}
                   onClose={() => setTaskId('')} />
  )
}
