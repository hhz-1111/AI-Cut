/** 上传预识别：选文件 → 逐条暂存（后端抽首帧 + AI 认分类）→ 人改分类 → 确认入库。
 *
 * 为什么不是"选完就直接传"：用户 2026-11-01 定的流程 —— 先让 AI 认、人确认。
 * 确认之前**不进素材库**，不然配镜会挑到用户还没要的素材。
 */

import { useRef, useState } from 'react'
import { confirmStagedMaterials, dropStagedMaterial, stageMaterial } from '../../api/client'
import type { StageConfirmResult } from '../../api/typesStaging'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'

/** 一次最多挂多少条待确认（跟后端的上限一致） */
export const MAX_PENDING = 20

export type StagedStatus = 'staging' | 'ready' | 'failed' | 'confirming' | 'done'

export interface StagedRow {
  key: string
  file: File
  status: StagedStatus
  percent: number
  stagingId: string
  /** 首帧缩略图（后端给的完整 URL） */
  thumbUrl: string
  /** AI 的建议分类 */
  suggested: string
  /** 为什么建议这个分类（没建议时也会说原因，比如没配 key） */
  why: string
  summary: string
  /** 人选定的分类：默认等于 AI 建议，可以改 */
  category: string
  /** 后端给的质量提醒（分辨率偏低 / 太短…）：只提醒，不拦 */
  warnings: string[]
  duplicateOf: string
  error: string
}

export interface StagedUpload {
  rows: StagedRow[]
  busy: boolean
  outcome: StageConfirmResult | null
  addFiles: (files: File[]) => void
  setCategory: (key: string, category: string) => void
  remove: (key: string) => void
  retry: (key: string) => void
  start: (uploader?: string) => Promise<StageConfirmResult | null>
  reset: () => void
}

const EMPTY: Omit<StagedRow, 'key' | 'file'> = {
  status: 'staging',
  percent: 0,
  stagingId: '',
  thumbUrl: '',
  suggested: '',
  why: '',
  summary: '',
  category: '',
  warnings: [],
  duplicateOf: '',
  error: '',
}

export function useStagedUpload(project: string): StagedUpload {
  const [rows, setRows] = useState<StagedRow[]>([])
  const [outcome, setOutcome] = useState<StageConfirmResult | null>(null)
  const seq = useRef(0)

  function patch(key: string, change: Partial<StagedRow>) {
    setRows((prev) => prev.map((row) => (row.key === key ? { ...row, ...change } : row)))
  }

  async function stageOne(row: StagedRow) {
    patch(row.key, { status: 'staging', percent: 0, error: '' })
    try {
      const staged = await stageMaterial({
        project,
        file: row.file,
        onProgress: (loaded, total) => {
          if (total > 0) patch(row.key, { percent: Math.round((loaded / total) * 100) })
        },
      })
      patch(row.key, {
        status: 'ready',
        percent: 100,
        stagingId: staged.staging_id,
        thumbUrl: staged.thumb_url,
        suggested: staged.suggested_category,
        why: staged.suggest_why,
        summary: staged.summary,
        duplicateOf: staged.duplicate_of,
        warnings: staged.warnings ?? [],
        category: staged.suggested_category,
      })
    } catch (exc) {
      patch(row.key, { status: 'failed', error: describeError(exc) })
    }
  }

  /** 一条一条暂存：每条都要调模型认画面，同时打十个请求只会互相等。 */
  async function stageAll(list: StagedRow[]) {
    for (const row of list) {
      await stageOne(row)
      // 用户可能中途把这条撤掉了：撤掉的不再继续
      if (!rows.some((item) => item.key === row.key)) continue
    }
  }

  function addFiles(files: File[]) {
    const videos = files.filter((file) => file.type.startsWith('video/'))
    if (videos.length < files.length) {
      toast('error', `有 ${files.length - videos.length} 个文件不是视频，已经跳过`)
    }
    if (videos.length === 0) return

    const pending = rows.filter((row) => row.status !== 'done').length
    const room = MAX_PENDING - pending
    if (room <= 0) {
      toast('error', `最多同时待确认 ${MAX_PENDING} 条，先确认或撤掉几条再传`)
      return
    }
    const taken = videos.slice(0, room)
    if (taken.length < videos.length) {
      toast('info', `一次最多 ${MAX_PENDING} 条，这次先收了 ${taken.length} 条`)
    }

    const added = taken.map((file) => ({ ...EMPTY, key: `st-${seq.current++}`, file }))
    setRows((prev) => [...prev, ...added])
    setOutcome(null)
    void stageAll(added)
  }

  function setCategory(key: string, category: string) {
    patch(key, { category })
  }

  /** 失败的重新走一遍（文件还在，不用重选）。 */
  function retry(key: string) {
    const row = rows.find((item) => item.key === key)
    if (!row || row.status !== 'failed') return
    void stageOne(row)
  }

  async function remove(key: string) {
    const row = rows.find((item) => item.key === key)
    setRows((prev) => prev.filter((item) => item.key !== key))
    if (!row?.stagingId) return
    try {
      await dropStagedMaterial(row.stagingId)
    } catch (exc) {
      toast('error', `撤掉时后端没删干净：${describeError(exc)}`)
    }
  }

  async function start(uploader?: string) {
    const ready = rows.filter((row) => row.status === 'ready')
    if (ready.length === 0) return null
    const missing = ready.filter((row) => !row.category)
    if (missing.length > 0) {
      toast('error', `还有 ${missing.length} 条没选分类：点开下拉选一个再确认`)
      return null
    }

    setRows((prev) => prev.map((row) =>
      row.status === 'ready' ? { ...row, status: 'confirming' } : row))
    try {
      const result = await confirmStagedMaterials({
        project,
        uploader,
        items: ready.map((row) => ({ staging_id: row.stagingId, category: row.category })),
      })
      const failed = new Map(result.failed.map((item) => [item.staging_id, item.reason]))
      setRows((prev) => prev.map((row) => {
        if (row.status !== 'confirming') return row
        const reason = failed.get(row.stagingId)
        return reason ? { ...row, status: 'failed', error: reason } : { ...row, status: 'done' }
      }))
      setOutcome(result)
      return result
    } catch (exc) {
      toast('error', describeError(exc))
      setRows((prev) => prev.map((row) =>
        row.status === 'confirming' ? { ...row, status: 'ready' } : row))
      return null
    }
  }

  function reset() {
    setRows([])
    setOutcome(null)
  }

  const busy = rows.some((row) => row.status === 'staging' || row.status === 'confirming')
  return { rows, busy, outcome, addFiles, setCategory, remove, retry, start, reset }
}
