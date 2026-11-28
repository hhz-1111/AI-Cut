import { navigate } from '../../router'
import type { EditorController } from '../../hooks/useEditor'
import { isDigitalHumanTimeline } from '../../lib/digitalTimeline'
import { Icon } from '../ui/Icon'

export interface EditorTopBarProps {
  editor: EditorController
  projectId: string
}

interface Status {
  text: string
  className: string
  live?: boolean
}

function statusOf(editor: EditorController): Status {
  if (editor.busy === 'generate') return { text: '正在生成字幕…', className: 'chip-live', live: true }
  if (editor.busy === 'import') return { text: '正在导入字幕…', className: 'chip-live', live: true }
  if (editor.busy === 'export') return { text: '正在导出字幕…', className: 'chip-live', live: true }
  if (editor.segments.length === 0) return { text: '还没有可替换的空镜', className: '' }
  const className = editor.mode === 'plan' ? 'chip-c1' : 'chip-c3'
  return {
    text: `${editor.segments.length} 段 · ${editor.draftLines.length} 条字幕`,
    className,
  }
}

function TopActions(props: { editor: EditorController; reuse: boolean }) {
  const { editor, reuse } = props
  return (
    <>
      {editor.mode === 'plan' && (
        <button type="button" className="btn btn-sm btn-ghost"
          disabled={editor.busy !== ''}
          onClick={editor.restoreAllAi}>
          全部恢复 AI 方案
        </button>
      )}
      <button
        type="button"
        className="ed-icon-btn"
        disabled={editor.busy !== ''}
        title="查看并恢复历史版本"
        aria-label="历史版本"
        onClick={editor.openHistory}
      >
        <Icon name="clock" size={15} />
      </button>
      <button
        type="button"
        className="btn btn-sm btn-primary"
        disabled={editor.busy !== ''}
        onClick={() => editor.requestExport('export')}
      >
        <Icon name="download" />
        {editor.busy === 'render' ? '渲染中…' : reuse ? '下载成片' : '导出视频'}
      </button>
    </>
  )
}

/** 顶栏保存状态：自动保存中 / 已保存 / 保存失败（红色，点一下重试）。 */
function SaveStatus({ editor }: { editor: EditorController }) {
  if (editor.saveError) {
    return (
      <button
        type="button"
        className="ed-save failed"
        title={`${editor.saveError}（点这里重试保存）`}
        onClick={editor.retrySave}
      >
        <span className="dot" />
        保存失败 · 点此重试
      </button>
    )
  }
  if (editor.unsavedIntervalCount > 0) {
    return (
      <span
        className="ed-save dirty"
        title="这些空镜区间还没选素材，写不进时间轴；选完素材才会保存，刷新页面会丢"
      >
        <span className="dot" />
        {editor.unsavedIntervalCount} 段空镜待选素材 · 未保存
      </span>
    )
  }
  const active = editor.saving || editor.dirty
  return (
    <span className={active ? 'ed-save dirty' : 'ed-save'}>
      <span className="dot" />
      {active ? '保存中…' : `已保存 · 第 ${editor.project?.version ?? 0} 版`}
    </span>
  )
}

export function EditorTopBar({ editor, projectId }: EditorTopBarProps) {
  const status = statusOf(editor)
  // 数字人工程没有“分析”这一步，返回直接回成片工程；智能换空镜仍回分析页。
  const digital = isDigitalHumanTimeline(editor.project?.timeline)
  const backHref = digital
    ? '#/digital-human'
    : `#/p/${encodeURIComponent(projectId)}/analyze`
  return (
    <header className="ed-top">
      <button
        type="button"
        className="ed-back"
        onClick={() => navigate(backHref)}
      >
        <Icon name="chevron-left" size={16} />
        返回
      </button>
      <div className="ed-crumb">
        {editor.projectName}
        <span>·</span>
        手动精修
      </div>
      <span className={`chip ${status.className}`}>
        {status.live ? <span className="dot-live" /> : <Icon name="check" size={12} />}
        {status.text}
      </span>
      <div className="spacer" />
      <SaveStatus editor={editor} />
      <TopActions editor={editor} reuse={editor.existingOutput !== null} />
    </header>
  )
}
