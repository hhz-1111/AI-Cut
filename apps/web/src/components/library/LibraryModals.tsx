import type { LibraryOverview } from '../../api/types'
import { CreateCategoryModal } from './CreateCategoryModal'
import { MaterialDetailModal } from './MaterialDetailModal'
import { TrashModal } from './TrashModal'
import { UploadModal } from './UploadModal'
import type { LibraryFeed } from './useLibraryFeed'
import type { LibraryPageState } from './useLibraryPage'

export interface LibraryModalsProps {
  overview: LibraryOverview
  feed: LibraryFeed
  page: LibraryPageState
  onChanged: () => void
}

export function LibraryModals({ overview, feed, page, onChanged }: LibraryModalsProps) {
  return (
    <>
      {page.detail && (
        <MaterialDetailModal
          material={page.detail}
          categories={overview.projects.find((item) => item.id === page.detail?.project)?.categories ?? []}
          onClose={() => page.setDetail(null)}
          onChanged={onChanged}
        />
      )}
      {page.uploadOpen && (
        <UploadModal
          projectId={feed.projectId}
          category={page.uploadCategory}
          initialFiles={page.pendingFiles ?? undefined}
          onUploaded={onChanged}
          onClose={page.closeUpload}
        />
      )}
      {page.createFor !== null && (
        <CreateCategoryModal
          projectId={page.createFor}
          projects={overview.projects}
          onClose={page.closeCreate}
          onCreated={page.createdCategory}
        />
      )}
      {page.trashOpen && <TrashModal onClose={page.closeTrash} onChanged={onChanged} />}
    </>
  )
}
