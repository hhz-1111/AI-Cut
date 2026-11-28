import { useState } from 'react'
import type { MaterialItem } from '../../api/types'
import { toast } from '../../lib/toast'
import type { LibraryFeed } from './useLibraryFeed'

export interface LibraryPageState {
  detail: MaterialItem | null
  uploadOpen: boolean
  /** 上传目标分类：文件直接进这个分类，不再让 AI 认 */
  uploadCategory: string
  /** 页面里拖进来的文件：交给上传弹窗，一打开就先收下 */
  pendingFiles: File[] | null
  createFor: string | null
  trashOpen: boolean
  setDetail: (item: MaterialItem | null) => void
  openUpload: (files?: File[], category?: string) => void
  closeUpload: () => void
  openCreate: (projectId: string) => void
  closeCreate: () => void
  openTrash: () => void
  closeTrash: () => void
  createdCategory: (name: string) => void
}

export function useLibraryPage(
  overviewLoaded: boolean,
  feed: LibraryFeed,
  reloadOverview: () => void,
): LibraryPageState {
  const [detail, setDetail] = useState<MaterialItem | null>(null)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadCategory, setUploadCategory] = useState('')
  const [pendingFiles, setPendingFiles] = useState<File[] | null>(null)
  const [createFor, setCreateFor] = useState<string | null>(null)
  const [trashOpen, setTrashOpen] = useState(false)

  function openUpload(files?: File[], category?: string) {
    if (!overviewLoaded) {
      toast('info', '素材库还没加载好，稍等一下')
      return
    }
    const target = category || feed.category
    if (!target) {
      toast('info', '先在左边点一个分类，再上传到这个分类')
      return
    }
    setUploadCategory(target)
    setPendingFiles(files && files.length > 0 ? files : null)
    setUploadOpen(true)
  }

  function openCreate(projectId: string) {
    setUploadOpen(false)
    setCreateFor(projectId || feed.projectId)
  }

  function createdCategory(name: string) {
    const target = createFor ?? feed.projectId
    setCreateFor(null)
    reloadOverview()
    feed.selectProject(target)
    feed.selectCategory(name)
  }

  return {
    detail,
    uploadOpen,
    uploadCategory,
    pendingFiles,
    createFor,
    trashOpen,
    setDetail,
    openUpload,
    closeUpload: () => {
      setUploadOpen(false)
      setPendingFiles(null)
    },
    openCreate,
    closeCreate: () => setCreateFor(null),
    openTrash: () => setTrashOpen(true),
    closeTrash: () => setTrashOpen(false),
    createdCategory,
  }
}
