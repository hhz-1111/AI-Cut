/** 工程详情弹窗：只看不改，数据都从首页已有的 ProjectDetail 里取。 */

import type { ProjectDetail } from '../../api/types'
import { formatDuration, formatRelativeTime, framesToSec } from '../../lib/format'
import { navigate } from '../../router'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'

const EMPTY = '—'

function sourceAssetId(project: ProjectDetail): string {
  const value = project.timeline.base?.asset_id
  return typeof value === 'string' ? value : ''
}

/** 时间轴里只有素材 id（形如「分类/文件名」），显示最后一段当源片文件名。 */
function sourceName(project: ProjectDetail): string {
  const assetId = sourceAssetId(project)
  if (!assetId) return EMPTY
  return assetId.split('/').filter(Boolean).pop() ?? assetId
}

function durationText(project: ProjectDetail): string {
  const sec = framesToSec(project.timeline.duration_frames ?? 0, project.timeline.fps ?? 30)
  return sec > 0 ? formatDuration(sec) : EMPTY
}

function canvasText(project: ProjectDetail): string {
  const canvas = project.timeline.canvas
  if (!canvas?.w || !canvas?.h) return EMPTY
  return `${canvas.w}×${canvas.h}`
}

function outputFileName(project: ProjectDetail): string {
  return project.output?.filename || project.output?.path || EMPTY
}

function hasOutput(project: ProjectDetail): boolean {
  return Boolean(project.output?.filename || project.output?.path)
}

function InfoRow({ label, value, title }: { label: string; value: string; title?: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd title={title}>{value}</dd>
    </div>
  )
}

export interface ProjectInfoModalProps {
  project: ProjectDetail
  onClose: () => void
}

export function ProjectInfoModal({ project, onClose }: ProjectInfoModalProps) {
  const brollCount = project.timeline.brolls?.length ?? 0
  const lineCount = project.timeline.subtitles?.lines?.length ?? 0
  const sourceId = sourceAssetId(project)

  function openProject() {
    onClose()
    navigate(`#/p/${encodeURIComponent(project.id)}/analyze`)
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="工程详情"
      width={560}
      footer={(
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose}>关闭</button>
          <button type="button" className="btn btn-primary" onClick={openProject}>
            打开工程 <Icon name="arrow-right" size={15} />
          </button>
        </>
      )}
    >
      <h4 className="proj-info-name">{project.title || project.id}</h4>
      <dl className="proj-info-grid">
        <InfoRow label="工程 ID" value={project.id} />
        <InfoRow label="创建时间" value={formatRelativeTime(project.created_at) || EMPTY}
          title={project.created_at} />
        <InfoRow label="最后修改" value={formatRelativeTime(project.updated_at) || EMPTY}
          title={project.updated_at} />
        <InfoRow label="时长" value={durationText(project)} />
        <InfoRow label="画布" value={canvasText(project)} />
        <InfoRow label="空镜段数" value={`${brollCount} 段`} />
        <InfoRow label="字幕条数" value={`${lineCount} 条`} />
        <InfoRow label="源片文件名" value={sourceName(project)} title={sourceId} />
        <InfoRow label="成片文件名" value={outputFileName(project)} />
        <InfoRow label="是否出过片" value={hasOutput(project) ? '已出过片' : '还没出过片'} />
      </dl>
    </Modal>
  )
}
