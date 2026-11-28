/** 上传弹窗：选文件 → 直接进当前分类 → 后台 AI 读懂画面。 */

import { useEffect, useRef, useState } from 'react'
import { formatBytes } from '../../lib/format'
import { toast } from '../../lib/toast'
import { Modal } from '../ui/Modal'
import { Icon } from '../ui/Icon'
import { UploadZone } from './UploadZone'
import { MAX_FILES, useDirectUpload, type DirectRow } from './useDirectUpload'

export interface UploadModalProps {
  projectId: string
  category: string
  initialFiles?: File[]
  onUploaded: () => void
  onClose: () => void
}

function UploadedState({ row }: { row: DirectRow }) {
  if (row.status === 'profiling') {
    return (
      <>
        <span className="spinner spinner-sm" />
        <span>AI 正在理解视频…</span>
      </>
    )
  }
  if (row.status === 'profiled') {
    return (
      <>
        <Icon name="check" size={14} />
        <span>已读懂</span>
      </>
    )
  }
  return <em title={row.error}>{row.error || '还没读懂'}</em>
}

function RowLine({ row, busy, onRemove, onReprofile }: {
  row: DirectRow
  busy: boolean
  onRemove: () => void
  onReprofile: () => void
}) {
  const uploaded = row.status === 'profiling' || row.status === 'profiled' || row.status === 'unread'
  return (
    <div className={`up-row ${row.status}`}>
      <span className="up-row-name">
        <b>{row.file.name}</b>
        <small>{formatBytes(row.file.size)}</small>
      </span>
      <span className="up-row-state">
        {row.status === 'uploading' && `${row.percent}%`}
        {row.status === 'failed' && <em>{row.error}</em>}
        {(row.status === 'profiling' || row.status === 'profiled' || row.status === 'unread') && (
          <UploadedState row={row} />
        )}
      </span>
      {row.status === 'unread' && (
        <button type="button" className="up-row-btn" onClick={onReprofile}>
          <Icon name="refresh" size={13} />
          重新读懂
        </button>
      )}
      {!busy && !uploaded && (
        <button type="button" className="up-row-del" onClick={onRemove} title="撤掉这个文件">
          <Icon name="x" size={14} />
        </button>
      )}
    </div>
  )
}

export function UploadModal(props: UploadModalProps) {
  const upload = useDirectUpload(props.projectId, props.category, props.onUploaded)
  const [finished, setFinished] = useState(false)
  const seeded = useRef(false)

  useEffect(() => {
    if (seeded.current || !props.initialFiles?.length) return
    seeded.current = true
    upload.addFiles(props.initialFiles)
  }, [props.initialFiles, upload])

  async function submit() {
    const count = await upload.start()
    if (count === 0) {
      toast('error', '没有上传成功的文件')
      return
    }
    setFinished(true)
    props.onUploaded()
  }

  const rows = upload.rows
  const unread = rows.filter((row) => row.status === 'unread').length
  const hint = rows.length === 0
    ? `一次最多 ${MAX_FILES} 条 · 直接进「${props.category}」`
    : `${rows.length} 个文件 · 已入库 ${upload.uploadedCount} 条${unread > 0 ? ` · ${unread} 条 AI 没读懂` : ''}`

  return (
    <Modal
      open
      onClose={props.onClose}
      title={`上传空镜 · ${props.category}`}
      dismissible={!upload.profiling}
      footer={finished ? (
        <>
          <span className="hint">
            {upload.profiling
              ? '文件已经进库，AI 正在理解视频，读完会自动显示在素材库里'
              : unread > 0
                ? '文件已经进库；没读懂的可以点「重新读懂」，或到素材详情里再读一次'
                : '文件已经进库，AI 也读完了'}
          </span>
          <button type="button" className="btn btn-primary" onClick={props.onClose}
            disabled={upload.profiling}>
            关闭
          </button>
        </>
      ) : (
        <>
          <span className="hint">{hint}</span>
          <button type="button" className="btn btn-ghost" onClick={props.onClose}
            disabled={upload.busy || upload.profiling}>
            取消
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void submit()}
            disabled={rows.length === 0 || upload.busy}>
            {upload.busy ? '上传中…' : '上传'}
          </button>
        </>
      )}
      width={620}
    >
      <UploadZone disabled={upload.busy || finished} onFiles={upload.addFiles}
        hint="支持 MP4 / MOV / MKV" />
      <div className="up-list">
        {rows.map((row) => (
          <RowLine key={row.key} row={row} busy={upload.busy}
            onRemove={() => upload.remove(row.key)}
            onReprofile={() => upload.reprofile(row.key)} />
        ))}
      </div>
    </Modal>
  )
}
