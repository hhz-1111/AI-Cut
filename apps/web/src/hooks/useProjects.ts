import { useCallback, useEffect, useState } from 'react'
import { getProject, listProjects } from '../api/client'
import type { ProjectDetail } from '../api/types'
import { useAsyncData } from './useAsyncData'

/** 一页 15 个 = 桌面 5 列 × 3 行。 */
const PROJECTS_PAGE_SIZE = 15

interface ProjectsPage {
  total: number
  projects: ProjectDetail[]
}

/** 全部摘要列表很便宜（不含 timeline），先整份拿；详情带 timeline 很大，只拉当前页。
 *  单条详情拿不到就跳过，不至于整页打不开。 */
async function loadPage(kind: string, page: number): Promise<ProjectsPage> {
  const summaries = await listProjects(kind)
  const start = (page - 1) * PROJECTS_PAGE_SIZE
  const picked = summaries.slice(start, start + PROJECTS_PAGE_SIZE)
  const details = await Promise.all(picked.map((item) => getProject(item.id).catch(() => null)))
  return {
    total: summaries.length,
    projects: details.filter((item): item is ProjectDetail => item !== null),
  }
}

export interface UseProjectsResult {
  /** 当前页的工程详情 */
  projects: ProjectDetail[]
  /** 全部工程数（来自摘要列表） */
  total: number
  page: number
  pageCount: number
  loading: boolean
  error: string
  setPage: (page: number) => void
  reload: () => void
}

/** 智能换空镜首页不传，默认只列 rework，数字人成片工程不会混进来。 */
export function useProjects(kind = 'rework'): UseProjectsResult {
  const [page, setPageState] = useState(1)
  const load = useCallback(() => loadPage(kind, page), [kind, page])
  const { data, loading, error, reload } = useAsyncData(load)
  const total = data?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / PROJECTS_PAGE_SIZE))

  // 工程被删/被清空后页数会变少：把页码夹回最后一页，别停在一个空页上
  useEffect(() => {
    if (page > pageCount) setPageState(pageCount)
  }, [page, pageCount])

  function setPage(next: number) {
    setPageState(Math.min(Math.max(next, 1), pageCount))
  }

  return {
    projects: data?.projects ?? [],
    total,
    page,
    pageCount,
    loading,
    error,
    setPage,
    reload,
  }
}
