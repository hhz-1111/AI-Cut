import { listTrash } from '../api/client'
import { AppShell } from '../components/AppShell'
import { LibraryModals } from '../components/library/LibraryModals'
import { LibraryWorkspace } from '../components/library/LibraryWorkspace'
import { useLibraryFeed } from '../components/library/useLibraryFeed'
import { useLibraryPage } from '../components/library/useLibraryPage'
import { useAsyncData } from '../hooks/useAsyncData'
import { useLibrary } from '../hooks/useLibrary'
import '../styles/library.css'

export interface LibraryPageProps {
  /** 从编辑页点「素材库管理」进来时，带回来的返回地址。 */
  backTo?: string
}

export function LibraryPage({ backTo }: LibraryPageProps) {
  const { overview, loading, error, reload } = useLibrary()
  const feed = useLibraryFeed(overview)
  const trash = useAsyncData(listTrash)
  const page = useLibraryPage(Boolean(overview), feed, reload)
  const trashCount = trash.data?.items.length ?? 0

  function refresh() {
    reload()
    feed.reload()
    trash.reload()
  }

  return (
    <>
      <AppShell active="library" overview={overview} wide>
        <LibraryWorkspace
          overview={overview}
          loading={loading}
          error={error}
          trashCount={trashCount}
          feed={feed}
          page={page}
          backTo={backTo}
          onRefresh={refresh}
        />
      </AppShell>
      {overview && <LibraryModals overview={overview} feed={feed} page={page} onChanged={refresh} />}
    </>
  )
}
