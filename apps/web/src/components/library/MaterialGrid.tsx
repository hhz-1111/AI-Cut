import type { MaterialItem, MaterialSort } from '../../api/types'
import type { UseMaterialsResult } from '../../hooks/useMaterials'
import { EmptyState } from '../ui/EmptyState'
import { Icon } from '../ui/Icon'
import { Spinner } from '../ui/Spinner'
import { MaterialCard } from './MaterialCard'
import { SORT_LABELS } from './materialMeta'

const SKELETON_COUNT = 8

function SkeletonGrid() {
  return (
    <div className="lib-grid">
      {Array.from({ length: SKELETON_COUNT }, (_, index) => (
        <div className="lib-skeleton" key={index} />
      ))}
    </div>
  )
}

function UploadTile({ label, onUpload }: { label: string; onUpload: () => void }) {
  return (
    <button type="button" className="upload-tile" onClick={onUpload}>
      <Icon name="plus" size={26} />
      <b>上传到「{label}」</b>
      <small>支持拖多个文件</small>
    </button>
  )
}

function ResultsError({ error, onRetry }: { error: string; onRetry: () => void }) {
  return (
    <div className="lib-error">
      <Icon name="warning" size={16} />
      <span>素材没读出来：{error}</span>
      <button type="button" className="btn btn-sm" onClick={onRetry}>
        重试
      </button>
    </div>
  )
}

function ResultsFoot({ materials, total }: { materials: UseMaterialsResult; total: number }) {
  if (materials.loading && materials.items.length > 0) {
    return <Spinner label="正在加载…" />
  }
  if (materials.hasMore) {
    return (
      <button type="button" className="btn btn-sm" onClick={materials.loadMore} disabled={materials.loading}>
        加载更多（还有 {total - materials.items.length} 条）
      </button>
    )
  }
  if (materials.items.length > 0) return <span>已显示全部 {materials.items.length} 条</span>
  return null
}

export interface MaterialGridProps {
  materials: UseMaterialsResult
  sort: MaterialSort
  categoryLabel: string
  onOpen: (item: MaterialItem) => void
  /** 只在点进分类后才有上传入口（分类是上传的必要条件） */
  onUpload?: () => void
}

export function MaterialGrid({ materials, sort, categoryLabel, onOpen, onUpload }: MaterialGridProps) {
  const { items, loading, error, reload } = materials
  const total = materials.page?.total ?? 0
  const empty = !loading && !error && items.length === 0

  return (
    <section className="lib-results">
      <div className="lib-count">
        {total} 条素材 · 当前显示 {items.length} 条 · 按{SORT_LABELS[sort]}排序
      </div>
      {error && <ResultsError error={error} onRetry={reload} />}
      {loading && items.length === 0 ? (
        <SkeletonGrid />
      ) : (
        <>
          <div className="lib-grid">
            {onUpload && <UploadTile label={categoryLabel} onUpload={onUpload} />}
            {items.map((item) => (
              <MaterialCard key={item.asset_id} item={item} onOpen={onOpen} />
            ))}
          </div>
          {empty && (
            <EmptyState
              icon="grid"
              title="这个筛选下没有素材"
              hint={onUpload ? '换个筛选，或者点上面的虚线格子上传几条。' : '先在左边点一个分类，再上传素材。'}
            />
          )}
        </>
      )}
      <div className="lib-foot">
        <ResultsFoot materials={materials} total={total} />
      </div>
    </section>
  )
}
