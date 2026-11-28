import { useState } from 'react'
import { listTrash, restoreTrash } from '../../api/client'
import type { TrashedItem } from '../../api/types'
import { useAsyncData } from '../../hooks/useAsyncData'
import { describeError } from '../../lib/errors'
import { formatRelativeTime } from '../../lib/format'
import { toast } from '../../lib/toast'
import { EmptyState } from '../ui/EmptyState'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'
import { Spinner } from '../ui/Spinner'

function TrashRow({ item, restoring, onRestore }: {
  item: TrashedItem
  restoring: boolean
  onRestore: () => void
}) {
  return (
    <li className="trash-row">
      <span className="trash-file">
        <strong>{item.filename}</strong>
        <small>
          {item.project} / {item.category} · {formatRelativeTime(item.trashed_at) || '时间未知'} 删的
        </small>
      </span>
      <button type="button" className="btn btn-sm" disabled={restoring} onClick={onRestore}>
        <Icon name="refresh" size={14} />
        {restoring ? '恢复中…' : '恢复'}
      </button>
    </li>
  )
}

function TrashBody({ loading, error, items, restoring, onRetry, onRestore }: {
  loading: boolean
  error: string
  items: TrashedItem[]
  restoring: string
  onRetry: () => void
  onRestore: (item: TrashedItem) => void
}) {
  if (loading) return <Spinner label="正在读取回收站…" />
  if (error) {
    return (
      <div className="up-error-strip">
        <Icon name="warning" size={15} />
        <span>回收站没读出来：{error}</span>
        <button type="button" className="btn btn-sm" onClick={onRetry}>
          重试
        </button>
      </div>
    )
  }
  if (items.length === 0) {
    return (
      <EmptyState
        icon="trash"
        title="回收站是空的"
        hint="这里会放删掉的素材；恢复后回到原来的分类，重名会加 (2)。"
      />
    )
  }
  return (
    <ul className="trash-list">
      {items.map((item) => (
        <TrashRow
          key={item.trash_id}
          item={item}
          restoring={restoring === item.trash_id}
          onRestore={() => onRestore(item)}
        />
      ))}
    </ul>
  )
}

export interface TrashModalProps {
  onClose: () => void
  onChanged: () => void
}

export function TrashModal({ onClose, onChanged }: TrashModalProps) {
  const { data, loading, error, reload } = useAsyncData(listTrash)
  const [restoring, setRestoring] = useState('')
  const items = data?.items ?? []

  async function restore(item: TrashedItem) {
    setRestoring(item.trash_id)
    try {
      await restoreTrash(item.trash_id)
      toast('ok', `「${item.filename}」已恢复`)
      reload()
      onChanged()
    } catch (exc) {
      toast('error', describeError(exc))
    } finally {
      setRestoring('')
    }
  }

  const footer = (
    <>
      <span className="hint">共 {items.length} 条 · 恢复后回到原来的分类</span>
      <button type="button" className="btn" onClick={onClose}>
        关闭
      </button>
    </>
  )

  return (
    <Modal
      open
      onClose={onClose}
      title="回收站"
      subtitle="删掉的素材先放这里；恢复后回到原来的分类，重名会加 (2)。"
      width={700}
      footer={footer}
    >
      <TrashBody
        loading={loading}
        error={error}
        items={items}
        restoring={restoring}
        onRetry={reload}
        onRestore={(item) => void restore(item)}
      />
    </Modal>
  )
}
