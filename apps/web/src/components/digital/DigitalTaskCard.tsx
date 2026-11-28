/** 数字人首页任务卡：动作、封面、任务状态。 */

import { digitalHumanVideoUrl, type DigitalHumanTask } from '../../api/clientDigitalHuman'
import { formatDuration } from '../../lib/format'
import { Icon } from '../ui/Icon'
import { openBrollDialog } from './AiBrollHost'
import { createHref, gradientOf, MODE_LABEL, stampOf } from './digitalHumanUi'

export function TaskDots() {
  return <span className="dh-dots" aria-hidden="true"><i /><i /><i /></span>
}

function TaskBadge({ task }: { task: DigitalHumanTask }) {
  if (task.status === 'failed') return <span className="chip dh-chip-fail">失败</span>
  if (task.fish_voice_state === 'missing') {
    return <span className="chip dh-chip-fail">音色失效</span>
  }
  if (task.status === 'generating') {
    return <span className="chip chip-live">生成中<TaskDots /></span>
  }
  if (task.status === 'queued') {
    const position = task.queue_position && task.queue_position > 0
      ? `（第 ${task.queue_position} 位）`
      : ''
    return <span className="chip chip-c4">排队中{position}</span>
  }
  if (task.status === 'ready') return <span className="chip chip-c3">已生成</span>
  if (task.audio_status === 'ready') return <span className="chip chip-c4">音频待确认</span>
  return <span className="chip">草稿</span>
}

export interface TaskCardProps {
  task: DigitalHumanTask
  onDelete: (task: DigitalHumanTask) => void
  onRename: (task: DigitalHumanTask) => void
  onRecreate: (task: DigitalHumanTask) => void
  onRetry: (task: DigitalHumanTask) => void
}

export function TaskCard({ task, onDelete, onRename, onRecreate, onRetry }: TaskCardProps) {
  const generating = task.status === 'generating'
  const queued = task.status === 'queued'
  const failed = task.status === 'failed'
  const downloadable = task.status === 'ready'
    && Boolean(task.video_path || task.hifly_task_id)
  const pending = task.status === 'draft' && task.mode !== 'import'
  const duration = task.duration_sec ?? task.audio_duration_sec
  const meta = [stampOf(task.created_at), MODE_LABEL[task.mode]]
  if (duration) meta.push(formatDuration(duration))

  return (
    <article className="dh-task">
      <div className="dh-task-top">
        <span className="dh-task-thumb"
              style={task.avatar_cover_url
                ? { backgroundImage: `url(${task.avatar_cover_url})`, backgroundSize: 'cover', backgroundPosition: 'center' }
                : { background: gradientOf(task.avatar_id || task.id) }}>
          {!task.avatar_cover_url && <Icon name="user" size={22} />}
        </span>
        <div className="dh-task-main">
          <div className="dh-task-title">
            <strong title={task.title}>{task.title}</strong>
            <TaskBadge task={task} />
          </div>
          <div className="dh-task-meta">
            {meta.map((text, index) => (
              <span key={text}>{index > 0 && <i />}{text}</span>
            ))}
          </div>
        </div>
      </div>
      {generating && <p className="dh-task-progress"><TaskDots />飞影正在合成，一般 1–3 分钟</p>}
      {queued && (
        <p className="dh-task-hint">
          排队中：前面那条生成完会自动提交，不需要再点一次。
        </p>
      )}
      {pending && (
        <p className="dh-task-hint">
          {task.audio_status === 'ready'
            ? (task.mode === 'audio'
              ? '音频已上传，点右下角「继续创作」确认。'
              : '音频已生成，点右下角「继续创作」确认。')
            : '这条任务还没生成数字人，点右下角「继续创作」。'}
        </p>
      )}
      {failed && task.error && <p className="dh-task-error">{task.error}</p>}
      {!generating && !queued && (
        <div className="dh-task-actions">
          {downloadable && (
            <a className="btn btn-sm" href={digitalHumanVideoUrl(task.id)}
               download={`${task.title || '数字人原片'}.mp4`}>
              <Icon name="download" size={15} />下载原片
            </a>
          )}
          {downloadable && (
            <button type="button" className="btn btn-sm btn-primary"
                    onClick={() => openBrollDialog(task.id)}>
              <Icon name="film" size={15} />AI 空镜
            </button>
          )}
          <button type="button" className="btn btn-sm" onClick={() => onRename(task)}>
            重命名
          </button>
          {failed && (
            <button type="button" className="btn btn-sm btn-primary" onClick={() => onRetry(task)}>
              重试
            </button>
          )}
          <span className="dh-task-tail">
            {pending ? (
              <a className="btn btn-sm btn-primary"
                 href={createHref(task.avatar_id, task.avatar_title || task.title,
                                  task.id, task.avatar_cover_url ?? '')}>
                继续创作 <Icon name="arrow-right" size={14} />
              </a>
            ) : task.mode !== 'import' ? (
              <button type="button" className="btn btn-sm" onClick={() => onRecreate(task)}>
                重新创作
              </button>
            ) : null}
            <button type="button" className="btn btn-sm btn-ghost dh-task-del"
                    onClick={() => onDelete(task)}>
              删除
            </button>
          </span>
        </div>
      )}
      {queued && (
        <div className="dh-task-actions">
          <button type="button" className="btn btn-sm" onClick={() => onRename(task)}>
            重命名
          </button>
          <span className="dh-task-tail">
            <button type="button" className="btn btn-sm btn-ghost dh-task-del"
                    onClick={() => onDelete(task)}>
              删除
            </button>
          </span>
        </div>
      )}
    </article>
  )
}
