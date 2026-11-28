import { useEffect, useMemo, useState } from 'react'
import type {
  LibraryOverview,
  LibraryProject,
  MaterialQuery,
  MaterialSort,
} from '../../api/types'
import { useMaterials, type UseMaterialsResult } from '../../hooks/useMaterials'
import { debounce } from '../../lib/debounce'

const SEARCH_DEBOUNCE_MS = 300
const PAGE_LIMIT = 48

export interface LibraryFeed {
  projectId: string
  project: LibraryProject | null
  category: string
  searchInput: string
  unprofiledOnly: boolean
  unusedOnly: boolean
  sort: MaterialSort
  query: MaterialQuery
  materials: UseMaterialsResult
  selectProject: (id: string) => void
  selectCategory: (name: string) => void
  changeSearch: (value: string) => void
  toggleUnprofiled: () => void
  toggleUnused: () => void
  changeSort: (sort: MaterialSort) => void
  clearFilters: () => void
  recentUploads: () => void
  reload: () => void
}

function useDefaultProject(overview: LibraryOverview | null, picked: string): string {
  return useMemo(() => {
    if (!overview || overview.projects.length === 0) return picked
    const exists = overview.projects.some((project) => project.id === picked)
    return exists ? picked : overview.projects[0].id
  }, [overview, picked])
}

export function useLibraryFeed(overview: LibraryOverview | null): LibraryFeed {
  const [pickedProject, setPickedProject] = useState('')
  const [category, setCategory] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [q, setQ] = useState('')
  const [unprofiledOnly, setUnprofiledOnly] = useState(false)
  const [unusedOnly, setUnusedOnly] = useState(false)
  const [sort, setSort] = useState<MaterialSort>('added')
  const projectId = useDefaultProject(overview, pickedProject)

  useEffect(() => debounce(() => setQ(searchInput.trim()), SEARCH_DEBOUNCE_MS), [searchInput])

  const query = useMemo<MaterialQuery>(
    () => ({
      project: projectId || undefined,
      category: category || undefined,
      q: q || undefined,
      unused: unusedOnly || undefined,
      // 未画像 = profiled:false；契约如此，但要 client.ts 真把 false 发出去（已报 Lead）。
      profiled: unprofiledOnly ? false : undefined,
      sort,
      limit: PAGE_LIMIT,
    }),
    [projectId, category, q, unusedOnly, unprofiledOnly, sort],
  )

  const materials = useMaterials(query)
  const project = overview?.projects.find((item) => item.id === projectId) ?? null

  function selectProject(id: string) {
    setPickedProject(id)
    setCategory('')
  }

  function clearFilters() {
    setUnprofiledOnly(false)
    setUnusedOnly(false)
  }

  function recentUploads() {
    clearFilters()
    setSort('added')
  }

  return {
    projectId,
    project,
    category,
    searchInput,
    unprofiledOnly,
    unusedOnly,
    sort,
    query,
    materials,
    selectProject,
    selectCategory: setCategory,
    changeSearch: setSearchInput,
    toggleUnprofiled: () => setUnprofiledOnly((value) => !value),
    toggleUnused: () => setUnusedOnly((value) => !value),
    changeSort: setSort,
    clearFilters,
    recentUploads,
    reload: materials.reload,
  }
}
