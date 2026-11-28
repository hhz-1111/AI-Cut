import { Fragment, useState, type MouseEvent } from 'react'
import { mediaThumbUrl } from '../api/client'
import type { ProjectDetail } from '../api/types'
import { formatDuration, formatRelativeTime, framesToSec } from '../lib/format'
import { navigate } from '../router'

export function baseAssetId(project: ProjectDetail): string {
  const value = project.timeline.base?.asset_id
  return typeof value === 'string' ? value : ''
}

function metaOf(project: ProjectDetail): string[] {
  const brollCount = project.timeline.brolls?.length ?? 0
  const parts = [`${brollCount} 段空镜`, formatRelativeTime(project.updated_at)]
  if (project.status === 'done' && project.output?.filename) parts.push(project.output.filename)
  return parts.filter(Boolean)
}

export interface ProjectCardProps {
  project: ProjectDetail
  /** asset_id -> 内容哈希：给封面缩略图加 ?v=，换文件后不会显示旧封面。 */
  mediaVersions?: Record<string, string>
  /** 右键时把工程和鼠标坐标交给首页，由首页决定开菜单 */
  onContextMenu: (project: ProjectDetail, x: number, y: number) => void
}

export function ProjectCard({ project, mediaVersions, onContextMenu }: ProjectCardProps) {
  const [thumbFailed, setThumbFailed] = useState(false)
  const assetId = baseAssetId(project)
  const showThumb = assetId !== '' && !thumbFailed
  const durationSec = framesToSec(project.timeline.duration_frames ?? 0, project.timeline.fps ?? 30)
  const open = () => navigate(`#/p/${encodeURIComponent(project.id)}/analyze`)

  function handleContextMenu(event: MouseEvent<HTMLElement>) {
    event.preventDefault()
    onContextMenu(project, event.clientX, event.clientY)
  }

  return (
    <article className="recent" onClick={open} onContextMenu={handleContextMenu}>
      <div className={showThumb ? 'cover' : 'cover cover-fallback'}>
        {showThumb && (
          <img
            className="cover-img"
            src={mediaThumbUrl(assetId, 1, 480, mediaVersions?.[assetId])}
            alt=""
            loading="lazy"
            onError={() => setThumbFailed(true)}
          />
        )}
        {durationSec > 0 && <span className="dur">{formatDuration(durationSec)}</span>}
      </div>
      <div className="body">
        <h3 title={project.title || project.id}>{project.title || project.id}</h3>
        <div className="row">
          {metaOf(project).map((text, index) => (
            <Fragment key={`${text}-${index}`}>
              {index > 0 && <i />}
              <span className="meta-item">{text}</span>
            </Fragment>
          ))}
        </div>
      </div>
    </article>
  )
}
