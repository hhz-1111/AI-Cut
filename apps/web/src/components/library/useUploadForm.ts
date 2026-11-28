/** 上传弹窗的状态：项目由当前页面定死，分类在待确认列表里逐条选。
 *
 * 用户 2026-11-01 的流程：选文件（≤10）→ AI 认 → 列出首帧和它给的建议分类
 * → 人可以改 → 确认才入库。所以这里没有"选项目/选分类"，也没有"留个名字"。
 */

import { useEffect, useRef } from 'react'
import type { LibraryCategory, LibraryProject } from '../../api/types'
import { type StagedUpload, useStagedUpload } from './useStagedUpload'

export interface UploadFormArgs {
  projects: LibraryProject[]
  /** 当前页面所在的项目：上传都归这个项目，不用再选 */
  projectId: string
  /** 页面级拖拽带进来的文件（弹窗一打开就先收下） */
  initialFiles?: File[]
  onUploaded: () => void
  onClose: () => void
}

export interface UploadFormModel {
  projectId: string
  projectLabel: string
  categories: LibraryCategory[]
  upload: StagedUpload
  /** 有可确认的就让点 */
  canConfirm: boolean
  hasCategories: boolean
  addFiles: (files: File[]) => void
  confirm: () => Promise<void>
  close: () => void
}

export function useUploadForm(args: UploadFormArgs): UploadFormModel {
  const upload = useStagedUpload(args.projectId)
  const project = args.projects.find((item) => item.id === args.projectId) ?? null
  const categories = project?.categories ?? []

  // 页面里直接拖进来的文件：弹窗一打开就先收下（只收一次）
  const seeded = useRef(false)
  useEffect(() => {
    if (seeded.current || !args.initialFiles?.length) return
    seeded.current = true
    upload.addFiles(args.initialFiles)
  }, [args.initialFiles, upload])

  async function confirm() {
    const result = await upload.start()
    if (result && result.uploaded.length > 0) args.onUploaded()
  }

  function close() {
    if (!upload.busy) args.onClose()
  }

  const ready = upload.rows.filter((row) => row.status === 'ready')
  return {
    projectId: args.projectId,
    projectLabel: project?.id ?? args.projectId,
    categories,
    upload,
    canConfirm: ready.length > 0 && ready.every((row) => Boolean(row.category)),
    hasCategories: categories.length > 0,
    addFiles: upload.addFiles,
    confirm,
    close,
  }
}
