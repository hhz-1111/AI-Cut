/** 数字人「成片工程」：只列数字人成片建的工程，去精修 / 下载成片 / 删除。 */

import { useEffect, useState } from 'react'
import { mediaThumbUrl } from '../../api/client'
import {
  deleteProject, listDigitalProjectDetails, outputUrl,
} from '../../api/clientDigitalHumanProjects'
import type { ProjectDetail } from '../../api/types'
import { useAsyncData, type AsyncData } from '../../hooks/useAsyncData'
import { useMediaVersionInfo } from '../../hooks/useMediaVersions'
import { forgetAnalysis } from '../../lib/analysisTracker'
import { describeError } from '../../lib/errors'
import { formatDuration, formatRelativeTime, framesToSec } from '../../lib/format'
import { toast } from '../../lib/toast'
import { baseAssetId } from '../ProjectCard'
import { EmptyState } from '../ui/EmptyState'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'
import { Spinner } from '../ui/Spinner'
import '../../styles/digitalProjects.css'

function editorHref(project: ProjectDetail): string {
  return `#/p/${encodeURIComponent(project.id)}/edit`
}

function thumbnailOf(project: ProjectDetail, versions: Record<string, string>,
                     ready: boolean): string {
  const assetId = baseAssetId(project)
  // 版本参数走统一入口（lib/mediaUrl）：同一封面只该有一个 URL，换文件后换 URL。
  // 版本还没问到就先不拼（避免先请求不带 v 的一份、再请求带 v 的一份）。
  return ready && assetId ? mediaThumbUrl(assetId, 1, 480, versions[assetId] ?? '') : ''
}

function canDownload(project: ProjectDetail): boolean {
  return Boolean(project.output?.filename)
}

function ProjectCover({ project, versions, ready }: {
  project: ProjectDetail
  versions: Record<string, string>
  ready: boolean
}) {
  const [failed, setFailed] = useState(false)
  const src = thumbnailOf(project, versions, ready)
  const showThumb = src !== '' && !failed
  return (
    <a className="dhp-cover" href={editorHref(project)} title="去精修">
      {showThumb ? (
        <img src={src} alt="" loading="lazy" onError={() => setFailed(true)} />
      ) : (
        <span className="dhp-cover-fallback"><Icon name="film" size={26} /></span>
      )}
      {project.timeline.duration_frames > 0 && (
        <span className="dhp-dur">
          {formatDuration(framesToSec(project.timeline.duration_frames, project.timeline.fps))}
        </span>
      )}
    </a>
  )
}

function ProjectActions({ project, onDelete }: {
  project: ProjectDetail
  onDelete: (project: ProjectDetail) => void
}) {
  return (
    <div className="dhp-actions">
      <a className="btn btn-sm btn-primary" href={editorHref(project)}>
        <Icon name="film" size={15} />去精修
      </a>
      {canDownload(project) && (
        <a className="btn btn-sm" href={outputUrl(project.id)}
           download={`${project.title || '数字人成片'}.mp4`}>
          <Icon name="download" size={15} />下载成片
        </a>
      )}
      <button type="button" className="btn btn-sm btn-ghost dhp-del"
              onClick={() => onDelete(project)}>
        删除
      </button>
    </div>
  )
}

function ProjectCardBody({ project }: { project: ProjectDetail }) {
  const brolls = project.timeline.brolls?.length ?? 0
  return (
    <div className="dhp-body">
      <h3 title={project.title || project.id}>{project.title || project.id}</h3>
      <div className="dhp-meta">
        <span>{brolls} 段空镜</span>
        <i />
        <span>{formatRelativeTime(project.updated_at)}</span>
      </div>
    </div>
  )
}

function ProjectsPanelBody({ feed, onDelete }: {
  feed: AsyncData<ProjectDetail[]>
  onDelete: (project: ProjectDetail) => void
}) {
  const items = feed.data ?? []
  // 封面缩略图要带版本（内容哈希），否则换源后可能还显示旧封面。
  const { versions: mediaVersions, readyFor } = useMediaVersionInfo(
    items.map((project) => baseAssetId(project)),
  )
  // 数字人工程不归智能换空镜分析管：清掉可能残留的失败气泡/缓存。
  useEffect(() => {
    for (const project of feed.data ?? []) forgetAnalysis(project.id)
  }, [feed.data])
  if (feed.loading && !feed.data) {
    return <div className="dh-panel-loading"><Spinner label="正在读取成片工程…" /></div>
  }
  if (feed.error && !feed.data) {
    return (
      <div className="dh-inline-error">
        <Icon name="warning" size={15} />
        <span>成片工程没读出来：{feed.error}</span>
        <button type="button" className="btn btn-sm" onClick={feed.reload}>重试</button>
      </div>
    )
  }
  if (items.length === 0) {
    return (
      <EmptyState icon="film" title="还没有成片工程"
        hint="生成任务后点任务卡上的「AI 空镜」→「应用到工程」，工程就会出现在这里，不会重新提交飞影。">
        <button type="button" className="btn btn-sm" onClick={feed.reload}>刷新看看</button>
      </EmptyState>
    )
  }
  return (
    <div className="dhp-grid">
      {items.map((project) => (
        <article className="dhp-card" key={project.id}>
          <ProjectCover project={project} versions={mediaVersions}
                        ready={readyFor(baseAssetId(project))} />
          <ProjectCardBody project={project} />
          <ProjectActions project={project} onDelete={onDelete} />
        </article>
      ))}
    </div>
  )
}

function DeleteProjectDialog({ project, onClose, onDeleted }: {
  project: ProjectDetail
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
      await deleteProject(project.id)
      toast('ok', '成片工程已删除')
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
    <Modal open onClose={onClose} title="删除成片工程" width={480} dismissible={!busy}
      footer={(
        <>
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="button" className="btn btn-danger" disabled={busy}
                  onClick={() => void remove()}>
            {busy ? '正在删除…' : '删除工程'}
          </button>
        </>
      )}>
      <p className="dh-delete-name">{project.title || project.id}</p>
      <div className="dh-delete-note">
        <Icon name="warning" size={15} />
        <span>只删这个工程和它的成片记录；数字人任务和飞影账号里的作品不受影响，也不会重新提交飞影。删除不能恢复。</span>
      </div>
      {error && (
        <div className="dh-inline-error">
          <Icon name="warning" size={15} /><span>{error}</span>
        </div>
      )}
    </Modal>
  )
}

export function DigitalProjectsPanel() {
  const feed = useAsyncData(listDigitalProjectDetails)
  const [deleting, setDeleting] = useState<ProjectDetail | null>(null)
  const items = feed.data ?? []

  return (
    <>
      <section className="dh-panel dhp-panel">
        <header className="dh-panel-head">
          <h2>成片工程</h2>
          <span className="dh-count">{items.length}</span>
          <p>只列数字人成片建的工程，智能换空镜首页看不到它们</p>
          <button type="button" className="dh-icon-btn" aria-label="刷新成片工程"
                  title="刷新成片工程" disabled={feed.loading} onClick={feed.reload}>
            <Icon name="refresh" size={15} />
          </button>
        </header>
        <ProjectsPanelBody feed={feed} onDelete={setDeleting} />
      </section>
      {deleting && (
        <DeleteProjectDialog
          project={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => { setDeleting(null); feed.reload() }}
        />
      )}
    </>
  )
}
