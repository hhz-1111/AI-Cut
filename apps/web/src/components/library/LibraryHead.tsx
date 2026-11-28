import type { LibraryOverview } from '../../api/types'
import { Icon } from '../ui/Icon'

export interface LibraryHeadProps {
  overview: LibraryOverview | null
  loading: boolean
  trashCount: number
  onRefresh: () => void
}

export function LibraryHead({
  overview, loading, trashCount, onRefresh,
}: LibraryHeadProps) {
  return (
    <div className="lib-head">
      <div>
        <span className="eyebrow">团队共用</span>
        <h1>素材库</h1>
        <p>按项目 / 分类存放；点进分类后上传，上传后自动读懂画面，AI 配镜只从这里挑。</p>
      </div>
      <div className="lib-head-side">
        <div className="lib-stats">
          <span className="info-pill">
            <b>{overview?.projects.length ?? 0}</b> 个项目
          </span>
          <span className="info-pill">
            <b>{overview?.total ?? 0}</b> 条素材
          </span>
          <span className="info-pill info-pill-warn">
            <b>{overview?.unprofiled ?? 0}</b> 条未画像
          </span>
          {trashCount > 0 && (
            <span className="info-pill">
              <b>{trashCount}</b> 条待清理
            </span>
          )}
        </div>
        <div className="lib-head-actions">
          <button type="button" className="btn btn-sm btn-ghost" onClick={onRefresh} disabled={loading}>
            <Icon name="refresh" size={15} />
            {loading ? '刷新中…' : '刷新'}
          </button>
        </div>
      </div>
    </div>
  )
}
