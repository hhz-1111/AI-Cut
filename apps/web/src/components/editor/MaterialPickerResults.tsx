import type { MaterialItem, MaterialSort } from '../../api/types'
import type { UseMaterialsResult } from '../../hooks/useMaterials'
import { EmptyState } from '../ui/EmptyState'
import { Icon } from '../ui/Icon'
import { Spinner } from '../ui/Spinner'
import { MaterialCard } from './MaterialCard'

export interface MaterialPickerResultsProps {
  keyword: string
  onKeyword: (value: string) => void
  sort: MaterialSort
  onSort: (sort: MaterialSort) => void
  feed: UseMaterialsResult
  neededFrames: number
  currentAssetId: string
  selectedId: string
  onSelect: (material: MaterialItem) => void
}

const SORTS: Array<{ key: MaterialSort; label: string }> = [
  { key: 'recommended', label: '默认排序' },
  { key: 'added', label: '最近加入' },
]

function ResultBody(props: MaterialPickerResultsProps) {
  const { feed } = props
  if (feed.loading && feed.items.length === 0) return <Spinner label="加载素材…" />
  if (feed.error) {
    return (
      <div className="ed-inline-error">
        <span>{feed.error}</span>
        <button type="button" className="btn btn-sm" onClick={feed.reload}>
          重试
        </button>
      </div>
    )
  }
  if (feed.items.length === 0) {
    return <EmptyState icon="search" title="这些条件下没有素材" hint="换个分类、清掉搜索词，或者关掉「只看够长的」。" />
  }
  return (
    <>
      <div className="mp-grid">
        {feed.items.map((material) => (
          <MaterialCard
            key={material.asset_id}
            material={material}
            neededFrames={props.neededFrames}
            current={material.asset_id === props.currentAssetId}
            selected={material.asset_id === props.selectedId}
            onSelect={() => props.onSelect(material)}
          />
        ))}
      </div>
      {feed.hasMore && (
        <div className="mp-more">
          <button type="button" className="btn btn-sm" onClick={feed.loadMore}>
            加载更多（已显示 {feed.items.length} / {feed.page?.total ?? 0}）
          </button>
        </div>
      )}
    </>
  )
}

export function MaterialPickerResults(props: MaterialPickerResultsProps) {
  return (
    <div className="mp-main">
      <div className="mp-searchbar">
        <div className="searchbox">
          <Icon name="search" />
          <input
            value={props.keyword}
            placeholder="搜文件名 / 画面 / 标签"
            onChange={(event) => props.onKeyword(event.target.value)}
          />
        </div>
        {SORTS.map((sort) => (
          <button
            key={sort.key}
            type="button"
            className={props.sort === sort.key ? 'mp-chip on' : 'mp-chip'}
            onClick={() => props.onSort(sort.key)}
          >
            {sort.label}
          </button>
        ))}
      </div>
      <div className="mp-scroll">
        <div className="mp-rec-label plain">
          全部 {props.feed.page?.total ?? 0} 条
        </div>
        <ResultBody {...props} />
      </div>
    </div>
  )
}
