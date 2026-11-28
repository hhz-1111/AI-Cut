import { useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { createProject, setSource, uploadSource } from '../api/client'
import type { LibraryOverview } from '../api/types'
import { describeError } from '../lib/errors'
import { activeAnalysisCount, ensureAnalysis } from '../lib/analysisTracker'
import { formatBytes } from '../lib/format'
import { emptyTimeline } from '../lib/timeline'
import { toast } from '../lib/toast'
import { Icon } from './ui/Icon'

/** 素材库一条空镜都没有时先把口播挡住：没有空镜可换，分析只会白花模型钱。 */
const EMPTY_LIBRARY_HINT = '素材库内暂无空镜，请先上传空镜再上传口播。'

/** 同时最多 5 条（分析和正在上传的合起来），和后端上限一致；前端先拦，别白传 4GB。 */
const MAX_ACTIVE = 5
const MAX_ACTIVE_HINT = `最多同时处理 ${MAX_ACTIVE} 条视频，等一条分析完再传新的`

/** 一次最多收 5 条：跟同时处理上限一致；多了也只会排更长的队。 */
const MAX_BATCH = MAX_ACTIVE

type Phase = 'waiting' | 'uploading' | 'creating' | 'starting' | 'error'

interface QueueItem {
  id: string
  file: File
  percent: number
  phase: Phase
  error: string
}

const PHASE_TEXT: Record<Phase, string> = {
  waiting: '排队中',
  uploading: '上传中',
  creating: '建工程中',
  starting: '起分析中',
  error: '没传上去',
}

function titleOf(file: File): string {
  return file.name.replace(/\.[^.]+$/, '').trim() || '新工程'
}

function IdleContent() {
  return (
    <>
      <div className="dz-icon">
        <Icon name="upload" size={30} />
      </div>
      <div className="dz-copy">
        <div className="dz-title">
          把视频拖到这里，或者 <span className="dz-link">选择文件</span>
        </div>
        <div className="dz-sub">
          一次最多 5 条；传完留在首页，右下角气泡会显示分析进度
        </div>
      </div>
      <div className="dz-formats">
        <span>MP4</span>
        <span>MOV</span>
        <span>MKV</span>
        <span>单个最大 4 GB</span>
      </div>
      <span className="dz-or">请直接上传不带前贴的后贴口播；第一次分析一条新片子约 3–7 分钟，之后同一素材会复用结果</span>
    </>
  )
}

/** 进度条整体进度：排队的不算，正在传的按百分比折算。 */
function overallPercent(items: QueueItem[]): number {
  if (items.length === 0) return 0
  const total = items.reduce((sum, item) => {
    if (item.phase === 'starting') return sum + 1
    if (item.phase === 'uploading') return sum + item.percent / 100
    if (item.phase === 'creating') return sum + 0.96
    return sum
  }, 0)
  return Math.round((total / items.length) * 100)
}

function QueueContent({ items }: { items: QueueItem[] }) {
  const started = items.filter((item) => item.phase === 'starting').length
  const failed = items.filter((item) => item.phase === 'error').length
  return (
    <div className="dz-progress">
      <div className="dz-icon">
        <Icon name="film" size={30} />
      </div>
      <div className="dz-file">
        <strong>正在排队上传 {items.length} 条视频</strong>
        <small>按顺序一条一条传；传完自动开始分析，可以留在首页等</small>
      </div>
      <ul style={{
        listStyle: 'none', margin: 0, padding: 0, width: '100%',
        display: 'flex', flexDirection: 'column', gap: 6,
      }}>
        {items.map((item) => (
          <li key={item.id} style={{
            display: 'flex', alignItems: 'center', gap: 8, width: '100%',
            textAlign: 'left', fontSize: 12, color: 'var(--ink-2)',
          }}>
            <span style={{
              flex: 1, minWidth: 0, overflow: 'hidden',
              textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }} title={item.file.name}>{item.file.name}</span>
            <span style={{ flex: 'none', color: 'var(--ink-4)' }}>
              {formatBytes(item.file.size)}
            </span>
            <span style={{
              flex: 'none', width: 82, textAlign: 'right',
              color: item.phase === 'error' ? 'var(--brand)' : 'var(--ink-2)',
            }}>
              {item.phase === 'uploading'
                ? `${PHASE_TEXT.uploading} ${item.percent}%`
                : PHASE_TEXT[item.phase]}
              {item.phase === 'error' && item.error ? `：${item.error}` : ''}
            </span>
          </li>
        ))}
      </ul>
      <div className="progress dz-bar">
        <div className="progress-fill" style={{ width: `${overallPercent(items)}%` }} />
      </div>
      <span className="dz-percent">
        {started}/{items.length} 条已开始分析{failed > 0 ? ` · ${failed} 条失败` : ''}
      </span>
    </div>
  )
}

interface DropzoneBoxProps {
  items: QueueItem[]
  busy: boolean
  onFiles: (files: File[]) => void
}

function DropzoneBox({ items, busy, onFiles }: DropzoneBoxProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)

  function pick(event: ChangeEvent<HTMLInputElement>) {
    const selected = [...(event.target.files ?? [])]
    event.target.value = ''
    if (selected.length > 0) onFiles(selected)
  }

  function drop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragging(false)
    if (busy) return
    const selected = [...event.dataTransfer.files]
    if (selected.length > 0) onFiles(selected)
  }

  const classes = ['dropzone', dragging ? 'drag' : '', busy ? 'busy' : ''].filter(Boolean).join(' ')
  return (
    <div
      className={classes}
      role="button"
      tabIndex={0}
      aria-disabled={busy}
      onClick={() => {
        if (!busy) inputRef.current?.click()
      }}
      onKeyDown={(event) => {
        if (event.key !== 'Enter' && event.key !== ' ') return
        event.preventDefault()
        if (!busy) inputRef.current?.click()
      }}
      onDragOver={(event) => {
        event.preventDefault()
        if (!busy) setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={drop}
    >
      <input ref={inputRef} type="file" accept="video/*" multiple hidden onChange={pick} />
      {busy && items.length > 0 ? <QueueContent items={items} /> : <IdleContent />}
    </div>
  )
}

type PatchItem = (id: string, next: Partial<QueueItem>) => void

/** 一条视频的完整流程：上传 → 建工程 → 设源片 → 后台起分析（不导航）。 */
async function submitOne(item: QueueItem, patch: PatchItem): Promise<boolean> {
  try {
    patch(item.id, { phase: 'uploading', percent: 0 })
    const asset = await uploadSource(item.file, (loaded, total) => {
      if (total > 0) patch(item.id, { percent: Math.round((loaded / total) * 100) })
    })
    patch(item.id, { phase: 'creating' })
    const project = await createProject(titleOf(item.file), emptyTimeline())
    await setSource(project.id, asset.asset_id)
    patch(item.id, { phase: 'starting' })
    // 任务交给全局 tracker：右下角气泡自动出现，用户留在首页就行。
    ensureAnalysis(project.id, { title: titleOf(item.file) })
    return true
  } catch (exc) {
    patch(item.id, { phase: 'error', error: describeError(exc) })
    return false
  }
}

/** 串行队列：一条传完（分析已起）再传下一条，避免 5 个上传并发抢带宽。 */
function useUploadQueue(): { items: QueueItem[]; busy: boolean; start: (files: File[]) => void } {
  const [items, setItems] = useState<QueueItem[]>([])
  const busyRef = useRef(false)

  function start(files: File[]) {
    if (busyRef.current || files.length === 0) return
    busyRef.current = true
    const batch = files.map((file, index): QueueItem => ({
      id: `${Date.now()}-${index}`,
      file,
      percent: 0,
      phase: 'waiting',
      error: '',
    }))
    setItems(batch)
    const patch: PatchItem = (id, next) => {
      setItems((prev) => prev.map((item) => (item.id === id ? { ...item, ...next } : item)))
    }
    void (async () => {
      let failed = 0
      for (const item of batch) {
        if (!(await submitOne(item, patch))) failed += 1
      }
      busyRef.current = false
      setItems([])
      if (failed === 0) {
        toast('ok', `已加入 ${batch.length} 条视频，分析任务在后台跑，右下角可以看进度`)
      } else {
        toast('error', `${failed} 条没传上去（${batch.length - failed} 条已经开始了），可以再拖进来重传`)
      }
    })()
  }

  return { items, busy: items.length > 0, start }
}

/** 传口播之前先看素材库：还没加载就等等；一条空镜都没有就提示先传空镜，别白花分析钱。 */
function blockReason(overview: LibraryOverview | null): string {
  if (!overview) return '素材库还在加载，稍等一下再传'
  return overview.total === 0 ? EMPTY_LIBRARY_HINT : ''
}

export function UploadDropzone({ overview }: { overview: LibraryOverview | null }) {
  const queue = useUploadQueue()
  const [blocked, setBlocked] = useState<{ text: string; library: boolean } | null>(null)

  function pickFiles(selected: File[]) {
    const reason = blockReason(overview)
    if (reason) {
      setBlocked(overview ? { text: reason, library: true } : null)
      toast(overview ? 'error' : 'info', reason)
      return
    }
    const videos = selected.filter((file) => file.type.startsWith('video/'))
    const skippedType = selected.length - videos.length
    if (skippedType > 0) toast('info', `只能传视频文件，已跳过 ${skippedType} 个`)
    if (videos.length === 0) return
    const capacity = MAX_ACTIVE - activeAnalysisCount()
    if (capacity <= 0) {
      setBlocked({ text: MAX_ACTIVE_HINT, library: false })
      toast('error', MAX_ACTIVE_HINT)
      return
    }
    const accepted = videos.slice(0, Math.min(MAX_BATCH, capacity))
    const dropped = videos.length - accepted.length
    if (dropped > 0) {
      toast('info', accepted.length < MAX_BATCH
        ? `最多同时处理 ${MAX_ACTIVE} 条视频，这次先收前 ${accepted.length} 条`
        : `一次最多传 ${MAX_BATCH} 条视频，多出来的 ${dropped} 条没加进来`)
    }
    setBlocked(null)
    queue.start(accepted)
  }

  return (
    <>
      <DropzoneBox items={queue.items} busy={queue.busy} onFiles={pickFiles} />
      {blocked && (
        <div className={blocked.library ? 'home-error' : 'home-error home-error-strong'}>
          <Icon name="warning" size={16} />
          <span>{blocked.text}</span>
          {blocked.library && <a className="btn btn-sm" href="#/library">去素材库上传空镜</a>}
        </div>
      )}
    </>
  )
}
