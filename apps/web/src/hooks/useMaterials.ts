import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { listLibraryMaterials } from '../api/client'
import type { MaterialItem, MaterialPage, MaterialQuery } from '../api/types'
import { describeError } from '../lib/errors'

const DEFAULT_LIMIT = 48

interface FeedState {
  page: MaterialPage | null
  items: MaterialItem[]
  loading: boolean
  error: string
}

const EMPTY_FEED: FeedState = { page: null, items: [], loading: true, error: '' }

function nextLoaded(prev: FeedState, page: MaterialPage, append: boolean): FeedState {
  return {
    page,
    items: append ? [...prev.items, ...page.items] : page.items,
    loading: false,
    error: '',
  }
}

export interface UseMaterialsResult extends FeedState {
  reload: () => void
  loadMore: () => void
  hasMore: boolean
}

export function useMaterials(query: MaterialQuery): UseMaterialsResult {
  const [state, setState] = useState<FeedState>(EMPTY_FEED)
  const [tick, setTick] = useState(0)
  const seqRef = useRef(0)
  const limit = query.limit ?? DEFAULT_LIMIT
  const queryKey = JSON.stringify(query)
  const stableQuery = useMemo(() => JSON.parse(queryKey) as MaterialQuery, [queryKey])

  const load = useCallback((offset: number, append: boolean) => {
    const seq = seqRef.current + 1
    seqRef.current = seq
    setState((prev) => ({ ...prev, loading: true, error: '' }))
    listLibraryMaterials({ ...stableQuery, limit, offset })
      .then((page) => {
        if (seq === seqRef.current) setState((prev) => nextLoaded(prev, page, append))
      })
      .catch((exc) => {
        if (seq !== seqRef.current) return
        setState((prev) => ({ ...prev, loading: false, error: describeError(exc) }))
      })
  }, [stableQuery, limit])

  useEffect(() => {
    void load(0, false)
  }, [load, tick])

  const loadMore = useCallback(() => {
    if (state.loading || !state.page || state.items.length >= state.page.total) return
    void load(state.items.length, true)
  }, [state, load])

  const reload = useCallback(() => setTick((count) => count + 1), [])
  const hasMore = state.page ? state.items.length < state.page.total : false
  return { ...state, reload, loadMore, hasMore }
}
