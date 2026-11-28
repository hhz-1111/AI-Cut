import { navigate } from '../../router'
import { Icon } from '../ui/Icon'
import { Spinner } from '../ui/Spinner'
import { EmptyState } from '../ui/EmptyState'

export function EditorLoading() {
  return (
    <div className="ed-centered">
      <Spinner label="加载工程…" />
    </div>
  )
}

export function EditorLoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="ed-centered">
      <EmptyState icon="warning" title="工程加载失败" hint={message}>
        <button type="button" className="btn" onClick={onRetry}>
          重试
        </button>
      </EmptyState>
    </div>
  )
}

export function EditorEmpty({ projectId }: { projectId: string }) {
  return (
    <div className="ed-centered">
      <EmptyState
        icon="film"
        title="先分析这条片子"
        hint="分析完才知道哪些空镜段可以换素材、字幕从哪来。"
      >
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => navigate(`#/p/${encodeURIComponent(projectId)}/analyze`)}
        >
          去分析
          <Icon name="arrow-right" />
        </button>
      </EmptyState>
    </div>
  )
}

export function EditorBanner(props: { text: string; onReload: () => void; onClose: () => void }) {
  return (
    <div className="ed-banner">
      <Icon name="warning" size={16} />
      <span>{props.text}</span>
      <button type="button" className="btn btn-sm" onClick={props.onReload}>
        重新加载
      </button>
      <button type="button" className="ed-banner-close" onClick={props.onClose} aria-label="关闭">
        <Icon name="x" size={14} />
      </button>
    </div>
  )
}

const NOTICE: Record<'no-plan' | 'no-segments', { text: string; action: string }> = {
  'no-plan': {
    text: '这条片子还没有分析方案：可以直接在空镜轨空白处右键「新建空镜区间」，再到右栏选素材；字幕也能改。重新分析后还能按文案自动配镜。',
    action: '去分析',
  },
  'no-segments': {
    text: '这次分析没有找到可替换的空镜区间：在空镜轨空白处右键「新建空镜区间」，再到右栏选素材就行。',
    action: '返回分析页',
  },
}

export function EditorNotice(props: { projectId: string; variant: 'no-plan' | 'no-segments' }) {
  const notice = NOTICE[props.variant]
  return (
    <div className="ed-notice">
      <Icon name="info" size={16} />
      <span>{notice.text}</span>
      <button
        type="button"
        className="btn btn-ghost btn-sm"
        onClick={() => navigate(`#/p/${encodeURIComponent(props.projectId)}/analyze`)}
      >
        {notice.action}
      </button>
    </div>
  )
}
