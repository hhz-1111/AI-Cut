/** 大素材选择器的筛选状态与两次查询：全部结果 + AI 推荐 3 条。 */

import { useEffect, useMemo, useState } from 'react'
import { debounce } from '../../lib/debounce'
import type { MaterialItem, MaterialQuery, MaterialSort } from '../../api/types'
import { useMaterials } from '../../hooks/useMaterials'

export type PickerSwitch = 'longEnough'

export interface PickerFilters {
  category: string
  keyword: string
  sort: MaterialSort
  longEnough: boolean
}

export interface MaterialPickerArgs {
  project: string
  category: string
  neededFrames: number
  sourceAsset: string
  initialKeyword: string
  currentAssetId: string
}

export function useMaterialPicker(args: MaterialPickerArgs) {
  const [filters, setFilters] = useState<PickerFilters>(() => ({
    category: args.category,
    keyword: '',
    sort: 'recommended',
    longEnough: false,
  }))
  const [keyword, setKeyword] = useState(args.initialKeyword)
  const [selected, setSelected] = useState<MaterialItem | null>(null)

  useEffect(() => debounce(() => {
    setFilters((prev) => ({ ...prev, keyword }))
  }, 300), [keyword])

  const base = useMemo<MaterialQuery>(
    () => ({
      project: args.project,
      category: filters.category || undefined,
      exclude: args.sourceAsset || undefined,
      min_frames: filters.longEnough ? args.neededFrames : undefined,
    }),
    [args.neededFrames, args.project, args.sourceAsset, filters],
  )
  const feedQuery = useMemo<MaterialQuery>(
    () => ({
      ...base,
      q: filters.keyword || undefined,
      sort: filters.sort,
      limit: 48,
    }),
    [base, filters.keyword, filters.sort],
  )
  const feed = useMaterials(feedQuery)

  useEffect(() => {
    if (feed.items.length === 0) return
    if (selected && feed.items.some((item) => item.asset_id === selected.asset_id)) return
    const current = feed.items.find((item) => item.asset_id === args.currentAssetId)
    setSelected(current ?? feed.items[0])
  }, [args.currentAssetId, feed.items, selected])

  const patch = (next: Partial<PickerFilters>) => {
    setFilters((prev) => ({ ...prev, ...next }))
  }
  const toggleSwitch = (key: PickerSwitch) => {
    if (key === 'longEnough') patch({ longEnough: !filters.longEnough })
  }

  return {
    filters,
    keyword,
    setKeyword,
    patch,
    toggleSwitch,
    feed,
    facets: feed.page?.facets ?? null,
    selected,
    setSelected,
  }
}

export type MaterialPickerState = ReturnType<typeof useMaterialPicker>
