/** 待确认列表：每行一条文件 —— 首帧缩略图 + 文件名 + AI 给的分类（可改）+ 撤掉。
 *
 * 这是用户 2026-11-01 要的核心交互：AI 认完之后**人能一眼核对**，
 * 认错了点下拉换一个，确认无误再上传。
 */

import { formatBytes } from '../../lib/format'
import type { LibraryCategory } from '../../api/types'
import { Icon } from '../ui/Icon'
import type { StagedRow, StagedStatus } from './useStagedUpload'

const STATE_TEXT: Record<StagedStatus, string> = {
  staging: '识别中…',
  ready: '',
  failed: '✗ 失败',
  confirming: '入库中…',
  done: '✓ 已入库',
}

function hintOf(row: StagedRow): string {
  const size = formatBytes(row.file.size)
  if (row.status === 'staging') return `${size} · 正在传 + 识别画面 ${row.percent}%`
  if (row.status === 'failed') return `${size} · ${row.error}`
  if (row.status === 'confirming') return `${size} · 正在入库…`
  if (row.status === 'done') return `${size} · 已入库`
  return size
}

function Thumb({ row }: { row: StagedRow }) {
  if (row.thumbUrl && row.status !== 'staging') {
    return (
      <span className="uth">
        <img src={row.thumbUrl} alt="" />
      </span>
    )
  }
  return (
    <span className="uth">
      <Icon name="film" size={14} />
    </span>
  )
}

function CategoryPick({ row, categories, onCategory }: {
  row: StagedRow
  categories: LibraryCategory[]
  onCategory: (name: string) => void
}) {
  if (row.status === 'done') {
    return <span className="up-cat-fixed">{row.category}</span>
  }
  return (
    <select
      className={`select up-cat${row.category ? '' : ' empty'}`}
      value={row.category}
      disabled={row.status !== 'ready'}
      title={row.why}
      onChange={(event) => onCategory(event.target.value)}
    >
      <option value="">选分类…</option>
      {categories.map((item) => (
        <option key={item.name} value={item.name}>
          {item.name}
        </option>
      ))}
    </select>
  )
}

function Notes({ row }: { row: StagedRow }) {
  if (row.status !== 'ready') return null
  return (
    <>
      {row.duplicateOf && <small className="up-note">库里已经有同一条了（内容完全一样）</small>}
      {row.warnings.map((text) => (
        <small key={text} className="up-note warn">
          {text}
        </small>
      ))}
    </>
  )
}

function StagedRowView({ row, categories, onCategory, onRemove, onRetry }: {
  row: StagedRow
  categories: LibraryCategory[]
  onCategory: (name: string) => void
  onRemove: () => void
  onRetry: () => void
}) {
  const classes = ['up-row', 'staged', row.status].filter(Boolean).join(' ')
  const closable = row.status !== 'done' && row.status !== 'confirming'
  return (
    <div className={classes}>
      <Thumb row={row} />
      <span className="uf">
        <strong title={row.file.name}>{row.file.name}</strong>
        <small>{hintOf(row)}</small>
        {row.status === 'ready' && row.why && <small className="muted">{row.why}</small>}
        <Notes row={row} />
        {row.status === 'staging' && (
          <span className="ubar">
            <i style={{ width: `${row.percent}%` }} />
          </span>
        )}
      </span>
      <CategoryPick row={row} categories={categories} onCategory={onCategory} />
      {row.status === 'failed' ? (
        <button type="button" className="btn btn-sm" onClick={onRetry}>
          重试
        </button>
      ) : closable ? (
        <button type="button" className="up-drop" title="撤掉这条" onClick={onRemove}>
          <Icon name="x" size={13} />
        </button>
      ) : (
        <span className="ustate">{STATE_TEXT[row.status]}</span>
      )}
    </div>
  )
}

export function UploadFileList({ rows, categories, onCategory, onRemove, onRetry }: {
  rows: StagedRow[]
  categories: LibraryCategory[]
  onCategory: (key: string, name: string) => void
  onRemove: (key: string) => void
  onRetry: (key: string) => void
}) {
  if (rows.length === 0) return null
  return (
    <div className="up-list">
      {rows.map((row) => (
        <StagedRowView
          key={row.key}
          row={row}
          categories={categories}
          onCategory={(name) => onCategory(row.key, name)}
          onRemove={() => onRemove(row.key)}
          onRetry={() => onRetry(row.key)}
        />
      ))}
    </div>
  )
}
