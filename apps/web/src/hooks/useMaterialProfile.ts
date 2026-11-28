/** 单条素材的 AI 读懂状态：在详情弹窗里点「开始读懂素材」后，轮询到有结论为止。 */

import { useEffect, useRef, useState } from 'react'
import { profileMaterial, profileStatus } from '../api/clientProfile'
import { describeError } from '../lib/errors'

const POLL_MS = 1500
const MAX_POLLS = 80

export interface MaterialProfile {
  profiled: boolean
  running: boolean
  error: string
  read: () => void
}

export function useMaterialProfile(
  assetId: string,
  profiled: boolean,
  onDone: () => void,
): MaterialProfile {
  const [done, setDone] = useState(profiled)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const alive = useRef(true)

  useEffect(() => () => { alive.current = false }, [])

  async function poll(round: number) {
    if (round > MAX_POLLS) {
      setRunning(false)
      setError('AI 读得有点久，关掉弹窗稍后再看')
      return
    }
    await new Promise((resolve) => window.setTimeout(resolve, POLL_MS))
    if (!alive.current) return
    let state
    try {
      state = (await profileStatus([assetId]))[assetId]
    } catch (exc) {
      setRunning(false)
      setError(describeError(exc))
      return
    }
    if (state?.state === 'running') {
      void poll(round + 1)
      return
    }
    setRunning(false)
    if (state?.state === 'done') {
      setDone(true)
      onDone()
      return
    }
    setError(state?.error || 'AI 没读懂这条素材，可以再试一次')
  }

  async function read() {
    setRunning(true)
    setError('')
    try {
      await profileMaterial(assetId)
    } catch (exc) {
      setRunning(false)
      setError(describeError(exc))
      return
    }
    void poll(0)
  }

  return { profiled: done, running, error, read: () => void read() }
}
