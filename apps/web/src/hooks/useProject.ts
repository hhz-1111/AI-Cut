import { useCallback } from 'react'
import { getProject } from '../api/client'
import type { ProjectDetail } from '../api/types'
import { useAsyncData } from './useAsyncData'

export interface UseProjectResult {
  project: ProjectDetail | null
  loading: boolean
  error: string
  reload: () => void
  setProject: (project: ProjectDetail | null) => void
}

export function useProject(projectId: string): UseProjectResult {
  const load = useCallback(() => getProject(projectId), [projectId])
  const { data, loading, error, reload, setData } = useAsyncData(load)
  return { project: data, loading, error, reload, setProject: setData }
}
