import type { UseMaterialsResult } from '../../hooks/useMaterials'
import { MaterialCard } from './MaterialCard'
import { Spinner } from '../ui/Spinner'

export interface MaterialQuickListProps {
  feed: UseMaterialsResult
  neededFrames: number
  currentAssetId: string
  pickedId: string
  keyword: string
  onPick: (assetId: string) => void
  onOpenAll: (keyword: string) => void
}

export function MaterialQuickList(props: MaterialQuickListProps) {
  const { feed, neededFrames, currentAssetId, pickedId, keyword, onPick, onOpenAll } = props
  if (feed.loading) return <Spinner label="找素材…" />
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
    return (
      <div className="ed-panel-empty">
        <span>这个分类下还没有素材，去大选择器翻别的分类。</span>
        <button type="button" className="btn btn-sm" onClick={() => onOpenAll(keyword)}>
          打开大选择器
        </button>
      </div>
    )
  }
  return (
    <div className="ed-mat-grid">
      {feed.items.map((item) => (
        <MaterialCard
          key={item.asset_id}
          material={item}
          neededFrames={neededFrames}
          selected={item.asset_id === pickedId}
          current={item.asset_id === currentAssetId}
          onSelect={() => onPick(item.asset_id)}
        />
      ))}
    </div>
  )
}
