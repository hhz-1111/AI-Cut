/** 直接上传：文件直接进当前分类；AI 读懂画面放后台，行里显示「AI 正在理解视频」。
 *
 * 为什么上传和 AI 分开：以前上传接口要等模型读完（抽 3 帧 + 调模型十几秒），
 * 用户以为上传卡住了。现在上传只等文件落盘，读懂状态靠轮询补。
 */

import { useRef, useState } from 'react'
import { uploadMaterial } from '../../api/client'
import { profileMaterial, profileStatus, type ProfileState } from '../../api/clientProfile'
import { sleep } from '../../lib/async'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'

export const MAX_FILES = 20
/** 轮询间隔 / 最多等多久（4 分钟读完 20 条绰绰有余，再等就是后端出问题了）。 */
const POLL_MS = 1500
const MAX_POLLS = 160

export type DirectStatus =
  | 'pending'
  | 'uploading'
  /** 文件已入库，AI 正在读画面 */
  | 'profiling'
  | 'profiled'
  /** 文件已入库，但 AI 没读成（或没配 key），可以手动重读 */
  | 'unread'
  /** 文件没传上去 */
  | 'failed'

export interface DirectRow {
  key: string
  file: File
  status: DirectStatus
  percent: number
  assetId: string
  error: string
}

export interface DirectUpload {
  rows: DirectRow[]
  busy: boolean
  /** 已经进库的条数（含 AI 还在读的） */
  uploadedCount: number
  /** 还有几条在等 AI */
  profiling: boolean
  addFiles: (files: File[]) => void
  remove: (key: string) => void
  start: () => Promise<number>
  reprofile: (key: string) => void
}

const EMPTY = { status: 'pending' as const, percent: 0, assetId: '', error: '' }

export function useDirectUpload(
  project: string,
  category: string,
  onSettled?: () => void,
): DirectUpload {
  const [rows, setRows] = useState<DirectRow[]>([])
  const seq = useRef(0)

  function patch(key: string, change: Partial<DirectRow>) {
    setRows((prev) => prev.map((row) => (row.key === key ? { ...row, ...change } : row)))
  }

  function applyStates(states: Record<string, ProfileState>) {
    setRows((prev) => prev.map((row) => {
      if (row.status !== 'profiling' || !row.assetId) return row
      const state = states[row.assetId]
      if (!state) return { ...row, status: 'unread', error: 'AI 没读到这条，可以再试一次' }
      if (state.state === 'running') return row
      if (state.state === 'done') return { ...row, status: 'profiled', error: '' }
      return { ...row, status: 'unread', error: state.error || '' }
    }))
  }

  /** 轮询等太久还没结论的，标成没读懂：保证关闭按钮一定会解锁。 */
  function markTimeout(assetIds: string[]) {
    setRows((prev) => prev.map((row) => {
      if (row.status !== 'profiling' || !assetIds.includes(row.assetId)) return row
      return { ...row, status: 'unread', error: 'AI 理解超时，可以到素材详情里重新读懂' }
    }))
  }

  /** 一直问到这批都有结论（done/failed）。结论到了通知外面刷新列表。
   *  单次请求失败继续等下一轮：直接 return 会让行永远停在 profiling，弹窗再也关不掉。 */
  async function watch(assetIds: string[]) {
    for (let round = 0; round < MAX_POLLS; round += 1) {
      await sleep(POLL_MS)
      let states: Record<string, ProfileState>
      try {
        states = await profileStatus(assetIds)
      } catch {
        continue
      }
      applyStates(states)
      // 没有 running 就是都有结论了：done / failed / idle（没配 key）
      if (!assetIds.some((id) => states[id]?.state === 'running')) {
        onSettled?.()
        return
      }
    }
    markTimeout(assetIds)
    onSettled?.()
  }

  function addFiles(files: File[]) {
    const videos = files.filter((file) => file.type.startsWith('video/'))
    if (videos.length < files.length) {
      toast('error', `有 ${files.length - videos.length} 个文件不是视频，已经跳过`)
    }
    if (videos.length === 0) return
    const room = MAX_FILES - rows.length
    if (room <= 0) {
      toast('error', `一次最多 ${MAX_FILES} 条，先传完或撤掉几条`)
      return
    }
    const taken = videos.slice(0, room)
    if (taken.length < videos.length) {
      toast('info', `一次最多 ${MAX_FILES} 条，这次先收了 ${taken.length} 条`)
    }
    setRows((prev) => [...prev, ...taken.map((file) => ({
      ...EMPTY, key: `up-${seq.current++}`, file,
    }))])
  }

  function remove(key: string) {
    setRows((prev) => prev.filter((row) => row.key !== key))
  }

  async function start(): Promise<number> {
    let uploaded = 0
    const assetIds: string[] = []
    const targets = rows.filter((row) => row.status === 'pending' || row.status === 'failed')
    for (const row of targets) {
      patch(row.key, { status: 'uploading', percent: 0, error: '' })
      try {
        const item = await uploadMaterial({
          project, category, file: row.file,
          onProgress: (loaded, total) => {
            if (total > 0) patch(row.key, { percent: Math.round((loaded / total) * 100) })
          },
        })
        uploaded += 1
        assetIds.push(item.asset_id)
        patch(row.key, {
          status: item.profiled ? 'profiled' : 'profiling',
          percent: 100,
          assetId: item.asset_id,
        })
      } catch (exc) {
        patch(row.key, { status: 'failed', error: describeError(exc) })
      }
    }
    if (assetIds.length > 0) void watch(assetIds)
    return uploaded
  }

  async function reprofile(key: string) {
    const row = rows.find((item) => item.key === key)
    if (!row?.assetId) return
    try {
      await profileMaterial(row.assetId)
    } catch (exc) {
      toast('error', describeError(exc))
      return
    }
    patch(key, { status: 'profiling', error: '' })
    void watch([row.assetId])
  }

  const uploaded = rows.filter((row) =>
    row.status === 'profiling' || row.status === 'profiled' || row.status === 'unread')
  return {
    rows,
    busy: rows.some((row) => row.status === 'uploading'),
    uploadedCount: uploaded.length,
    profiling: rows.some((row) => row.status === 'profiling'),
    addFiles,
    remove,
    start,
    reprofile: (key) => void reprofile(key),
  }
}
