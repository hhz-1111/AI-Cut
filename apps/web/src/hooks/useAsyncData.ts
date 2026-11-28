/** 列表/详情类数据的通用加载：loading + error + reload，省得每个 hook 抄一遍。 */

import { useCallback, useEffect, useState } from 'react'
import { describeError } from '../lib/errors'

export interface AsyncData<T> {
  data: T | null
  loading: boolean
  error: string
  reload: () => void
  setData: (data: T | null) => void
}

/** load 必须是稳定引用（模块函数或用 useCallback 包），否则会反复重拉。 */
export function useAsyncData<T>(load: () => Promise<T>): AsyncData<T> {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [tick, setTick] = useState(0)

  useEffect(() => {
    let alive = true
    setLoading(true)
    setError('')
    load()
      .then((result) => {
        if (!alive) return
        setData(result)
        setLoading(false)
      })
      .catch((exc) => {
        if (!alive) return
        setError(describeError(exc))
        setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [load, tick])

  const reload = useCallback(() => setTick((count) => count + 1), [])

  return { data, loading, error, reload, setData }
}
