import { useEffect, useRef, useState, type RefObject } from 'react'
import type { LibraryOverview, ProjectDetail } from '../api/types'
import { AppShell } from '../components/AppShell'
import { ProjectCard, baseAssetId } from '../components/ProjectCard'
import { UploadDropzone } from '../components/UploadDropzone'
import { ProjectContextMenu, type ProjectMenuAnchor } from '../components/home/ProjectContextMenu'
import { ProjectDeleteModal } from '../components/home/ProjectDeleteModal'
import { ProjectInfoModal } from '../components/home/ProjectInfoModal'
import { ProjectRenameModal } from '../components/home/ProjectRenameModal'
import { Icon } from '../components/ui/Icon'
import { Spinner } from '../components/ui/Spinner'
import { useLibrary } from '../hooks/useLibrary'
import { useMediaVersions } from '../hooks/useMediaVersions'
import { useProjects, type UseProjectsResult } from '../hooks/useProjects'
import '../styles/home.css'

type OpenProjectMenu = (project: ProjectDetail, x: number, y: number) => void

/** 右键菜单和三个弹窗共用一个状态机：同一时刻只开一个，切换时不用管谁先关。 */
type ProjectPanel =
  | ({ kind: 'menu' } & ProjectMenuAnchor)
  | { kind: 'info'; project: ProjectDetail }
  | { kind: 'rename'; project: ProjectDetail }
  | { kind: 'delete'; project: ProjectDetail }

function HomeIntro() {
  return (
    <section className="home-hero">
      <span className="eyebrow">开始一个新片子</span>
      <h1>
        <span className="hero-line">让剪辑变得简单，</span>
        <span className="hero-line hero-line-dim">把时间留给</span>
        <span className="hero-line hero-line-dim hero-line-last">更重要的事。</span>
      </h1>
      <p className="home-hero-sub">
        <span>迭代口播，整理空镜，</span>
        <span>让 <b>AI</b> 开始。</span>
      </p>
    </section>
  )
}

function LibraryStrip({ overview }: { overview: LibraryOverview | null }) {
  if (!overview || overview.projects.length === 0) return null
  return (
    <a className="lib-strip" href="#/library">
      <span className="lsi">
        <Icon name="folder" size={20} />
      </span>
      <div className="lsi-copy">
        <h3>团队素材库</h3>
        <p>按项目 / 分类存放，上传后自动读懂画面；配镜只从这里挑</p>
      </div>
      <span className="lsp">
        {overview.projects.map((project) => (
          <span key={project.id}>
            {project.id} {project.total}
          </span>
        ))}
        {overview.unprofiled > 0 && (
          <span className="lsp-warn">{overview.unprofiled} 条未画像</span>
        )}
      </span>
      <span className="spacer" />
      <span className="btn btn-sm">
        管理素材 <Icon name="arrow-right" size={14} />
      </span>
    </a>
  )
}

function ErrorCard({ error, onRetry }: { error: string; onRetry: () => void }) {
  return (
    <div className="home-error">
      <Icon name="warning" size={16} />
      <span>最近工程没读出来：{error}</span>
      <button type="button" className="btn btn-sm" onClick={onRetry}>
        重试
      </button>
    </div>
  )
}

function EmptyProjects() {
  return (
    <div className="empty home-empty">
      <Icon name="film" size={26} />
      <strong>还没有工程</strong>
      <p>先上传一条不带前贴的后贴口播，分析完就会自动出现在这里。</p>
    </div>
  )
}

function ProjectsSection({ feed, onMenu }: { feed: UseProjectsResult; onMenu: OpenProjectMenu }) {
  const topRef = useRef<HTMLElement>(null)
  useScrollOnPage(feed.page, topRef)
  return (
    <section className="home-projects" ref={topRef}>
      <div className="home-section-head">
        <h2>最近编辑</h2>
        <span className="muted tiny">
          {feed.loading && feed.total === 0 ? '正在读取工程…' : `共 ${feed.total} 个工程`}
        </span>
      </div>
      <ProjectContent feed={feed} onMenu={onMenu} />
    </section>
  )
}

/** 翻页后把列表滚回顶部：用户点「下一页」时人在页面底部，不滚会直接停在最后一行。 */
function useScrollOnPage(page: number, topRef: RefObject<HTMLElement | null>): void {
  const lastPage = useRef(page)
  useEffect(() => {
    if (page === lastPage.current) return
    lastPage.current = page
    topRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' })
  }, [page, topRef])
}

/** 翻页：只有一页时不渲染，别摆一排点不动的按钮。 */
function ProjectPager({ page, pageCount, onPage }: {
  page: number
  pageCount: number
  onPage: (page: number) => void
}) {
  if (pageCount <= 1) return null
  return (
    <div className="recent-pager">
      <button type="button" className="btn btn-sm" disabled={page <= 1}
        onClick={() => onPage(page - 1)}>
        上一页
      </button>
      <span className="pager-info">第 {page} / {pageCount} 页</span>
      <button type="button" className="btn btn-sm" disabled={page >= pageCount}
        onClick={() => onPage(page + 1)}>
        下一页
      </button>
    </div>
  )
}

function ProjectContent({ feed, onMenu }: { feed: UseProjectsResult; onMenu: OpenProjectMenu }) {
  const mediaVersions = useMediaVersions(feed.projects.map(baseAssetId))
  if (feed.loading) {
    return (
      <div className="home-loading">
        <Spinner label="正在读取最近工程…" />
      </div>
    )
  }
  if (feed.error) return <ErrorCard error={feed.error} onRetry={feed.reload} />
  if (feed.total === 0) return <EmptyProjects />
  return (
    <>
      <div className="recent-grid">
        {feed.projects.map((project) => (
          <ProjectCard
            key={project.id}
            project={project}
            mediaVersions={mediaVersions}
            onContextMenu={onMenu}
          />
        ))}
      </div>
      <ProjectPager page={feed.page} pageCount={feed.pageCount} onPage={feed.setPage} />
    </>
  )
}

export function HomePage() {
  const { overview } = useLibrary()
  const projects = useProjects()
  const [panel, setPanel] = useState<ProjectPanel | null>(null)
  const close = () => setPanel(null)
  const reloadAndClose = () => { setPanel(null); projects.reload() }

  return (
    <>
      <AppShell active="home" overview={overview}>
        <HomeIntro />
        <UploadDropzone overview={overview} />
        <ProjectsSection feed={projects} onMenu={(project, x, y) => setPanel({ kind: 'menu', project, x, y })} />
        <LibraryStrip overview={overview} />
      </AppShell>
      {panel?.kind === 'menu' && (
        <ProjectContextMenu
          anchor={panel}
          onInfo={(project) => setPanel({ kind: 'info', project })}
          onRename={(project) => setPanel({ kind: 'rename', project })}
          onDelete={(project) => setPanel({ kind: 'delete', project })}
          onClose={close}
        />
      )}
      {panel?.kind === 'info' && <ProjectInfoModal project={panel.project} onClose={close} />}
      {panel?.kind === 'rename' && (
        <ProjectRenameModal project={panel.project} onClose={close} onRenamed={reloadAndClose} />
      )}
      {panel?.kind === 'delete' && (
        <ProjectDeleteModal project={panel.project} onClose={close} onDeleted={reloadAndClose} />
      )}
    </>
  )
}
