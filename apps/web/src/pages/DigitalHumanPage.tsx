/** 数字人成片首页：左边选形象进创作页，右边看每条任务的进度、下载原片。 */

import { useEffect, useMemo, useRef, useState } from 'react'
import {
  deleteDigitalHumanTask,
  listDigitalHumanAvatars,
  listDigitalHumanTasks,
  pollDigitalHumanTask,
  type DigitalHumanAvatar,
  type DigitalHumanTask,
} from '../api/clientDigitalHuman'
import { listDigitalProjectIds } from '../api/clientDigitalHumanProjects'
import { AppShell } from '../components/AppShell'
import { AiBrollHost } from '../components/digital/AiBrollHost'
import { TaskCard } from '../components/digital/DigitalTaskCard'
import { DigitalProjectsPanel } from '../components/digital/DigitalProjectsPanel'
import { createHref, gradientOf } from '../components/digital/digitalHumanUi'
import {
  importVideo, recreateTask, renameTask, retryTask,
} from '../components/digital/taskActions'
import { EmptyState } from '../components/ui/EmptyState'
import { Icon } from '../components/ui/Icon'
import { Modal } from '../components/ui/Modal'
import { Spinner } from '../components/ui/Spinner'
import { useAsyncData, type AsyncData } from '../hooks/useAsyncData'
import { useLibrary } from '../hooks/useLibrary'
import { forgetAnalysis } from '../lib/analysisTracker'
import { describeError } from '../lib/errors'
import { toast } from '../lib/toast'
import '../styles/digitalHuman.css'

/** 飞影那边一条要 1–3 分钟；4 秒问一次够快，又不至于把后端刷爆。 */
const POLL_MS = 4000

function AvatarTile({ item }: { item: DigitalHumanAvatar }) {
  return (
    <a className="dh-avatar" href={createHref(item.avatar, item.title, '', item.cover_url ?? '')}
       title={`用「${item.title}」开始创作`}>
      <span className="dh-avatar-img"
            style={item.cover_url
              ? { backgroundImage: `url(${item.cover_url})`, backgroundSize: 'cover', backgroundPosition: 'center' }
              : { background: gradientOf(item.avatar) }}>
        {!item.cover_url && <span className="dh-avatar-ic"><Icon name="user" size={28} /></span>}
      </span>
      <strong className="dh-avatar-name" title={item.title}>{item.title}</strong>
      <small className="dh-avatar-meta">飞影 · 我的形象</small>
    </a>
  )
}

function AvatarBody({ avatars }: { avatars: AsyncData<DigitalHumanAvatar[]> }) {
  const items = avatars.data ?? []
  if (avatars.loading && !avatars.data) {
    return <div className="dh-panel-loading"><Spinner label="正在读取数字人形象…" /></div>
  }
  if (avatars.error && !avatars.data) {
    return (
      <div className="dh-inline-error">
        <Icon name="warning" size={15} />
        <span>形象没读出来：{avatars.error}</span>
        <button type="button" className="btn btn-sm" onClick={avatars.reload}>重试</button>
      </div>
    )
  }
  if (items.length === 0) {
    return (
      <EmptyState icon="user" title="还没读到数字人形象"
        hint="先在飞影网站上创建自己的数字人，再点右上角「刷新形象」。">
        <button type="button" className="btn btn-sm" onClick={avatars.reload}>刷新形象</button>
      </EmptyState>
    )
  }
  return (
    <div className="dh-avatar-grid">
      {items.map((item) => <AvatarTile key={item.avatar} item={item} />)}
    </div>
  )
}

function AvatarPanel({ avatars }: { avatars: AsyncData<DigitalHumanAvatar[]> }) {
  return (
    <section className="dh-panel">
      <header className="dh-panel-head">
        <span className="dh-step">1</span>
        <h2>选择数字人</h2>
        <p>只显示你自己账号里的形象 · 共 {avatars.data?.length ?? 0} 个</p>
      </header>
      <AvatarBody avatars={avatars} />
    </section>
  )
}

function NoticeBar({ active, queued }: { active: DigitalHumanTask | null; queued: number }) {
  const text = active
    ? `「${active.title}」正在生成；还可以继续提交，最多排队 10 条。`
    : `有 ${queued} 条任务在排队，前面完成后会自动开始。`
  return (
    <div className="dh-notice">
      <span className="dot-live" />
      <p>{text}</p>
      <span className="dh-notice-tag">{active ? '飞影合成中' : '排队中'}</span>
    </div>
  )
}

/** 顶部两个分页：创作（形象 + 任务）/ 成片工程（数字人成片建的工程）。 */
type HomeTab = 'create' | 'projects'

function HomeTabs({ tab, onChange }: { tab: HomeTab; onChange: (tab: HomeTab) => void }) {
  return (
    <div className="dh-tabs" role="tablist" aria-label="数字人成片分页">
      <button type="button" role="tab" aria-selected={tab === 'create'}
              className={tab === 'create' ? 'on' : ''} onClick={() => onChange('create')}>
        创作
      </button>
      <button type="button" role="tab" aria-selected={tab === 'projects'}
              className={tab === 'projects' ? 'on' : ''} onClick={() => onChange('projects')}>
        成片工程
      </button>
    </div>
  )
}

function TaskBody({ tasks, onDelete, onRename, onRecreate, onRetry }: {
  tasks: AsyncData<DigitalHumanTask[]>
  onDelete: (task: DigitalHumanTask) => void
  onRename: (task: DigitalHumanTask) => void
  onRecreate: (task: DigitalHumanTask) => void
  onRetry: (task: DigitalHumanTask) => void
}) {
  const items = tasks.data ?? []
  if (tasks.loading && !tasks.data) {
    return <div className="dh-panel-loading"><Spinner label="正在读取任务…" /></div>
  }
  if (tasks.error && !tasks.data) {
    return (
      <div className="dh-inline-error">
        <Icon name="warning" size={15} />
        <span>任务没读出来：{tasks.error}</span>
        <button type="button" className="btn btn-sm" onClick={tasks.reload}>重试</button>
      </div>
    )
  }
  if (items.length === 0) {
    return (
      <EmptyState icon="film" title="还没有数字人任务"
        hint="点左边的形象进创作页，写完文案或传完音频，任务就会出现在这里。" />
    )
  }
  return (
    <div className="dh-task-list">
      {items.map((task) => (
        <TaskCard key={task.id} task={task} onDelete={onDelete}
                  onRename={onRename} onRecreate={onRecreate} onRetry={onRetry} />
      ))}
    </div>
  )
}

function TaskPanel({ tasks, onDelete, onRename, onRecreate, onRetry }: {
  tasks: AsyncData<DigitalHumanTask[]>
  onDelete: (task: DigitalHumanTask) => void
  onRename: (task: DigitalHumanTask) => void
  onRecreate: (task: DigitalHumanTask) => void
  onRetry: (task: DigitalHumanTask) => void
}) {
  return (
    <section className="dh-panel">
      <header className="dh-panel-head">
        <h2>我的任务</h2>
        <span className="dh-count">{tasks.data?.length ?? 0}</span>
        <button type="button" className="dh-icon-btn" aria-label="刷新任务列表"
                title="刷新任务列表" disabled={tasks.loading} onClick={tasks.reload}>
          <Icon name="refresh" size={15} />
        </button>
      </header>
      <TaskBody tasks={tasks} onDelete={onDelete} onRename={onRename}
                onRecreate={onRecreate} onRetry={onRetry} />
    </section>
  )
}

function DeleteTaskDialog({ task, onClose, onDeleted }: {
  task: DigitalHumanTask
  onClose: () => void
  onDeleted: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function remove() {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await deleteDigitalHumanTask(task.id)
      toast('ok', '任务已删除')
      onDeleted()
    } catch (exc) {
      const text = describeError(exc)
      setError(text)
      toast('error', text)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal open onClose={onClose} title="删除数字人任务" width={460} dismissible={!busy}
      footer={(
        <>
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="button" className="btn btn-danger" disabled={busy}
                  onClick={() => void remove()}>
            {busy ? '正在删除…' : '删除任务'}
          </button>
        </>
      )}>
      <p className="dh-delete-name">{task.title}</p>
      <div className="dh-delete-note">
        <Icon name="warning" size={15} />
        <span>这条任务记录和本地原片会一起删掉，不能恢复。飞影账号里已经生成的作品不受影响。</span>
      </div>
      {error && (
        <div className="dh-inline-error">
          <Icon name="warning" size={15} /><span>{error}</span>
        </div>
      )}
    </Modal>
  )
}

/** 只轮询「生成中」的任务；组件卸掉/没有生成中的任务就停，避免空转。 */
function useTaskPolling(tasks: DigitalHumanTask[] | null, reload: () => void): void {
  const running = useMemo(
    () => (tasks ?? []).filter((task) => task.status === 'generating'),
    [tasks],
  )
  useEffect(() => {
    if (running.length === 0) return
    let alive = true
    let timer = 0
    const tick = async () => {
      await Promise.all(running.map((task) => pollDigitalHumanTask(task.id).catch(() => null)))
      if (!alive) return
      reload()
      timer = window.setTimeout(() => void tick(), POLL_MS)
    }
    timer = window.setTimeout(() => void tick(), POLL_MS)
    return () => {
      alive = false
      window.clearTimeout(timer)
    }
  }, [running, reload])
}

export function DigitalHumanPage() {
  const { overview } = useLibrary()
  const avatars = useAsyncData(listDigitalHumanAvatars)
  const tasks = useAsyncData(listDigitalHumanTasks)
  const [tab, setTab] = useState<HomeTab>('create')
  const [deleting, setDeleting] = useState<DigitalHumanTask | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const [importing, setImporting] = useState(false)
  useTaskPolling(tasks.data, tasks.reload)
  useEffect(() => {
    // 数字人工程不该有智能换空镜的分析记录：进页面先把残留的失败气泡清掉。
    void listDigitalProjectIds()
      .then((ids) => { for (const id of ids) forgetAnalysis(id) })
      .catch(() => undefined)
  }, [])
  useEffect(() => {
    const reload = () => avatars.reload()
    window.addEventListener('cut:settings-changed', reload)
    return () => window.removeEventListener('cut:settings-changed', reload)
  }, [avatars.reload])
  const activeTask = useMemo(
    () => (tasks.data ?? []).find((task) => task.status === 'generating') ?? null,
    [tasks.data],
  )
  const queuedCount = useMemo(
    () => (tasks.data ?? []).filter((task) => task.status === 'queued').length,
    [tasks.data],
  )

  async function onRename(task: DigitalHumanTask) {
    if (await renameTask(task)) tasks.reload()
  }

  async function onRetry(task: DigitalHumanTask) {
    await retryTask(task)
    tasks.reload()
  }

  async function onFile(file: File | undefined) {
    if (!file || importing) return
    setImporting(true)
    const task = await importVideo(file)
    setImporting(false)
    if (task) tasks.reload()
    if (fileRef.current) fileRef.current.value = ''
  }

  return (
    <>
      <AppShell active="digitalHuman" overview={overview} wide>
        <header className="dh-head">
          <div>
            <span className="eyebrow">数字人成片</span>
            <h1 className="dh-title">选一个数字人形象，开始生成</h1>
            <p className="dh-sub">点形象进入创作页；生成成功后回这里下载原片。</p>
          </div>
          <div className="dh-head-actions">
            <span className="info-pill">
              <Icon name="clock" size={13} />最多同时排队 10 条
            </span>
            <button type="button" className="btn btn-sm"
                    disabled={avatars.loading} onClick={avatars.reload}>
              <Icon name="refresh" size={15} />刷新形象
            </button>
            <button type="button" className="btn btn-sm" disabled={importing}
                    onClick={() => fileRef.current?.click()}>
              <Icon name="download" size={15} />导入视频
            </button>
            <input ref={fileRef} type="file" accept="video/mp4,video/quicktime" hidden
                   onChange={(event) => void onFile(event.target.files?.[0])} />
          </div>
        </header>
        <HomeTabs tab={tab} onChange={setTab} />
        {tab === 'create' ? (
          <>
            {(activeTask || queuedCount > 0) && (
              <NoticeBar active={activeTask} queued={queuedCount} />
            )}
            <div className="dh-home">
              <AvatarPanel avatars={avatars} />
              <TaskPanel tasks={tasks} onDelete={setDeleting}
                         onRename={(task) => void onRename(task)}
                         onRecreate={(task) => void recreateTask(task)}
                         onRetry={(task) => void onRetry(task)} />
            </div>
          </>
        ) : (
          <DigitalProjectsPanel />
        )}
      </AppShell>
      {deleting && (
        <DeleteTaskDialog
          task={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => { setDeleting(null); tasks.reload() }}
        />
      )}
      <AiBrollHost />
    </>
  )
}
