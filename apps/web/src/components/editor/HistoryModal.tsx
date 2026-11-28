/** 工程历史版本弹窗：整份时间轴快照的列表与恢复。 */

import { useEffect, useState } from 'react'
import { ApiError, listHistory, restoreHistory } from '../../api/client'
import type { ProjectHistoryEntry } from '../../api/types'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import { Modal } from '../ui/Modal'
import { Spinner } from '../ui/Spinner'
import '../../styles/history.css'

export interface HistoryModalProps {
  projectId: string
  currentVersion: number
  onClose: () => void
  onRestored: () => void
}

function formatSavedAt(raw: string): string {
  if (!raw) return '时间未知'
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(date)
}

function restoreMessage(exc: unknown): string {
  if (exc instanceof ApiError) {
    if (exc.status === 409) return '工程刚被别处改过，请关闭历史版本后重新打开再试'
    if (exc.status === 404) return exc.message || '这一版历史已经找不到了'
  }
  return describeError(exc)
}

function historyBody(
  loading: boolean,
  error: string,
  entries: ProjectHistoryEntry[],
  currentVersion: number,
  disabled: boolean,
  onPick: (version: number) => void,
) {
  if (loading) return <Spinner label="正在读取历史版本…" />
  if (error) return <p className="ed-confirm-text">{error}</p>
  if (entries.length === 0) {
    return <p className="ed-history-empty">还没有历史版本。每次保存后会留一份时间轴快照。</p>
  }
  return (
    <div className="ed-history-list">
      {entries.map((entry) => {
        const current = entry.version === currentVersion
        return (
          <button
            key={entry.version}
            type="button"
            className={current ? 'ed-history-row current' : 'ed-history-row'}
            disabled={current || disabled}
            onClick={() => onPick(entry.version)}
          >
            <span className="ed-history-version">第 {entry.version} 版</span>
            <span className="ed-history-time">{formatSavedAt(entry.saved_at)}</span>
            {current
              ? <span className="ed-history-current">当前版本</span>
              : <span className="ed-history-action">恢复</span>}
          </button>
        )
      })}
    </div>
  )
}

export function HistoryModal(props: HistoryModalProps) {
  const { projectId, currentVersion, onClose, onRestored } = props
  const [entries, setEntries] = useState<ProjectHistoryEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [confirmVersion, setConfirmVersion] = useState<number | null>(null)
  const [restoring, setRestoring] = useState(false)

  useEffect(() => {
    let alive = true
    setLoading(true)
    setError('')
    listHistory(projectId, 20)
      .then((rows) => {
        if (alive) setEntries(rows)
      })
      .catch((exc) => {
        if (alive) setError(describeError(exc))
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [projectId])

  const confirmRestore = async () => {
    if (confirmVersion === null) return
    setRestoring(true)
    setError('')
    try {
      await restoreHistory(projectId, confirmVersion)
      toast('ok', `已恢复到第 ${confirmVersion} 版`)
      onRestored()
    } catch (exc) {
      setError(restoreMessage(exc))
      setConfirmVersion(null)
    } finally {
      setRestoring(false)
    }
  }

  const footer = confirmVersion !== null ? (
    <>
      <span className="hint">恢复到第 {confirmVersion} 版？当前未保存的修改会丢</span>
      <button type="button" className="btn btn-sm" disabled={restoring} onClick={() => setConfirmVersion(null)}>
        取消
      </button>
      <button type="button" className="btn btn-sm btn-primary" disabled={restoring} onClick={confirmRestore}>
        {restoring ? '恢复中…' : '确认恢复'}
      </button>
    </>
  ) : (
    <>
      <span className="hint">恢复会把字幕、样式、空镜区间一起回退</span>
      <button type="button" className="btn btn-sm" onClick={onClose}>
        关闭
      </button>
    </>
  )

  return (
    <Modal
      open
      onClose={restoring ? () => {} : onClose}
      title="历史版本"
      subtitle="每次保存都会留一份时间轴快照"
      width={560}
      footer={footer}
    >
      {historyBody(loading, error, entries, currentVersion, restoring, setConfirmVersion)}
    </Modal>
  )
}
