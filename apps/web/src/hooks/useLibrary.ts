import { listLibrary } from '../api/client'
import type { LibraryOverview } from '../api/types'
import { useAsyncData } from './useAsyncData'

export interface UseLibraryResult {
  overview: LibraryOverview | null
  loading: boolean
  error: string
  reload: () => void
}

export function useLibrary(): UseLibraryResult {
  const { data, loading, error, reload } = useAsyncData(listLibrary)
  return { overview: data, loading, error, reload }
}
