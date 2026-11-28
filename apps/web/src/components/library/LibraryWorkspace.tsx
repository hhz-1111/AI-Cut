import { useState, type DragEvent } from 'react'
import { deleteCategory } from '../../api/clientLibraryOps'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import type { LibraryOverview, MaterialItem } from '../../api/types'
import { Icon } from '../ui/Icon'
import { CategoryRail } from './CategoryRail'
import { LibraryHead } from './LibraryHead'
import { LibraryToolbar } from './LibraryToolbar'
import { MaterialGrid } from './MaterialGrid'
import { ProjectTabs } from './ProjectTabs'
import type { LibraryFeed } from './useLibraryFeed'
import type { LibraryPageState } from './useLibraryPage'

function OverviewError({ error, onRetry }: { error: string; onRetry: () => void }) {
  return (
    <div className="lib-error lib-error-top">
      <Icon name="warning" size={16} />
      <span>素材库没读出来：{error}</span>
      <button type="button" className="btn btn-sm" onClick={onRetry}>
        重试
      </button>
    </div>
  )
}

function RailColumn({ feed, trashCount, onOpenTrash, onCreateCategory, onDeleteCategory }: {
  feed: LibraryFeed
  trashCount: number
  onOpenTrash: () => void
  onCreateCategory: () => void
  onDeleteCategory: () => void
}) {
  return (
    <CategoryRail
      project={feed.project}
      selectedCategory={feed.category}
      unprofiledOnly={feed.unprofiledOnly}
      trashCount={trashCount}
      onSelectCategory={feed.selectCategory}
      onToggleUnprofiled={feed.toggleUnprofiled}
      onShowRecent={feed.recentUploads}
      onOpenTrash={onOpenTrash}
      onCreateCategory={onCreateCategory}
      onDeleteCategory={onDeleteCategory}
    />
  )
}

function MainColumn({ feed, categoryLabel, onOpen, onUpload }: {
  feed: LibraryFeed
  categoryLabel: string
  onOpen: (item: MaterialItem) => void
  /** 没点进分类时是 undefined：上传入口只在分类里出现 */
  onUpload?: () => void
}) {
  return (
    <main className="lib-main">
      <LibraryToolbar
        searchInput={feed.searchInput}
        unprofiledOnly={feed.unprofiledOnly}
        sort={feed.sort}
        unprofiledCount={feed.project?.unprofiled ?? 0}
        onSearch={feed.changeSearch}
        onToggleUnprofiled={feed.toggleUnprofiled}
        onClearFilters={feed.clearFilters}
        onSort={feed.changeSort}
      />
      <MaterialGrid
        materials={feed.materials}
        sort={feed.sort}
        categoryLabel={categoryLabel}
        onOpen={onOpen}
        onUpload={onUpload}
      />
    </main>
  )
}

export interface LibraryWorkspaceProps {
  overview: LibraryOverview | null
  loading: boolean
  error: string
  trashCount: number
  feed: LibraryFeed
  page: LibraryPageState
  /** 从编辑页进来时给一个返回按钮。 */
  backTo?: string
  onRefresh: () => void
}

export function LibraryWorkspace(props: LibraryWorkspaceProps) {
  const { feed, page } = props
  const [dragging, setDragging] = useState(false)
  const category = feed.project?.categories.find((item) => item.name === feed.category)
  const categoryLabel = category?.name || feed.category || '全部'

  /** 页面级拖拽上传（用户 2026-11-01 要的）：拖到分类页任意位置就收，
   *  项目跟着当前页面走，不用再选。 */
  function onDragOver(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer.types.includes('Files')) return
    event.preventDefault()
    setDragging(true)
  }

  function onDragLeave(event: DragEvent<HTMLDivElement>) {
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) return
    setDragging(false)
  }

  async function removeCategory() {
    if (!feed.category) return
    try {
      const result = await deleteCategory(feed.projectId, feed.category)
      toast('ok', `分类「${feed.category}」删了，${result.trashed} 条素材进了回收站`)
      feed.selectCategory('')
      props.onRefresh()
    } catch (exc) {
      toast('error', describeError(exc))
    }
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragging(false)
    const files = Array.from(event.dataTransfer.files)
    if (files.length > 0) page.openUpload(files, feed.category)
  }

  return (
    <div className="lib-page" onDragOver={onDragOver} onDragLeave={onDragLeave} onDrop={onDrop}>
      <LibraryHead
        overview={props.overview}
        loading={props.loading}
        trashCount={props.trashCount}
        onRefresh={props.onRefresh}
      />
      {props.error && <OverviewError error={props.error} onRetry={props.onRefresh} />}
      {props.backTo && (
        <div className="lib-back-row">
          <a className="lib-back" href={props.backTo}>
            <Icon name="chevron-left" size={14} />
            返回到手动精修
          </a>
        </div>
      )}
      <ProjectTabs
        projects={props.overview?.projects ?? []}
        selected={feed.projectId}
        onSelect={feed.selectProject}
      />
      <div className="lib-layout">
        <RailColumn
          feed={feed}
          trashCount={props.trashCount}
          onOpenTrash={page.openTrash}
          onCreateCategory={() => page.openCreate(feed.projectId)}
          onDeleteCategory={() => void removeCategory()}
        />
        <MainColumn
          feed={feed}
          categoryLabel={categoryLabel}
          onOpen={page.setDetail}
          onUpload={feed.category ? () => page.openUpload(undefined, feed.category) : undefined}
        />
      </div>
      {dragging && (
        <div className="lib-drop-mask">
          <div className="lib-drop-card">
            松开就传到「{feed.category || '当前分类'}」
          </div>
        </div>
      )}
    </div>
  )
}
