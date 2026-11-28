/** 导出成片的弹窗（手动精修页 + 自动出片页共用）。壳只负责标题/三态切换/底部按钮。 */

import { useCallback, type ReactNode } from 'react'
import type { ProjectDetail, RenderResult } from '../../api/types'
import { parseFps } from '../../lib/format'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'
import { Spinner } from '../ui/Spinner'
import { ExportForm } from './ExportForm'
import { ExportResult } from './ExportResult'
import { canvasChoices, fpsChoices, submitBlockedReason } from './exportModel'
import { useExportRunner } from './useExportRunner'
import '../../styles/export.css'

export interface ExportDialogProps {
  open: boolean
  projectId: string
  project: ProjectDetail | null
  /** export = 先填设置再导；preview = 直接用工程上次的角标设置快速出一版。 */
  mode: 'export' | 'preview'
  /** 打开时就有可复用的成片（预览按钮命中缓存）。 */
  seedResult?: RenderResult | null
  onClose: () => void
  onApplied?: (result: RenderResult) => void
  onBusyChange?: (busy: boolean) => void
}

function PreviewError(props: { message: string; onRetry: () => void }) {
  return (
    <div className="exp-preview-error">
      <div className="exp-problem-head">
        <Icon name="warning" size={15} />
        预览没成功
      </div>
      <p>{props.message}</p>
      <button type="button" className="btn btn-sm" onClick={props.onRetry}>
        <Icon name="refresh" size={13} />
        重试
      </button>
    </div>
  )
}

function RenderProgress({ message }: { message?: string }) {
  return (
    <div className="exp-loading">
      <span className="exp-loading-ico">
        <Icon name="film" size={22} />
      </span>
      <Spinner label={message || '正在渲染成片，通常要几十秒…'} />
      <p>字幕和角标会直接烧进画面，渲染期间别关页面。</p>
    </div>
  )
}

export function ExportDialog(props: ExportDialogProps) {
  const { open, projectId, project, mode } = props
  const runner = useExportRunner({
    projectId,
    open,
    mode,
    project,
    seedResult: props.seedResult,
    onApplied: props.onApplied,
    onBusyChange: props.onBusyChange,
  })
  const rendering = runner.phase === 'rendering'
  const fps = parseFps(project?.timeline?.fps ?? 30)
  const choices = canvasChoices(project?.timeline?.canvas)
  const rates = fpsChoices(project?.timeline?.fps)
  // onClose 每次渲染都换新引用的话，Modal 里那个"Esc 关闭 + 锁滚动"的 effect 会反复重跑；
  // 用 useCallback 固定住，弹窗重绘时不再动 body 的 overflow。
  const close = useCallback(() => {
    if (rendering) return
    props.onClose()
  }, [rendering, props.onClose])

  function body(): ReactNode {
    if (rendering) return <RenderProgress message={runner.progressText} />
    if (mode === 'preview') {
      if (runner.result) {
        return (
          <ExportResult
            projectId={projectId}
            fps={fps}
            mode={mode}
            result={runner.result}
            onAgain={runner.again}
          />
        )
      }
      const message = runner.error || runner.optionsError
      if (message) {
        return (
          <PreviewError
            message={message}
            onRetry={runner.optionsError ? runner.reloadOptions : runner.retry}
          />
        )
      }
      return (
        <div className="exp-loading">
          <Spinner label="正在准备预览成片…" />
        </div>
      )
    }
    if (runner.phase === 'result' && runner.result) {
      return (
        <ExportResult
          projectId={projectId}
          fps={fps}
          mode={mode}
          result={runner.result}
          onAgain={runner.again}
        />
      )
    }
    return (
      <ExportForm
        options={runner.options}
        optionsError={runner.optionsError}
        draft={runner.draft}
        canvasChoices={choices}
        fpsChoices={rates}
        problems={runner.problems}
        notes={runner.notes}
        checking={runner.checking}
        checked={runner.checked}
        error={runner.error}
        updateDraft={runner.updateDraft}
        reloadOptions={runner.reloadOptions}
      />
    )
  }

  function footer(): ReactNode {
    if (rendering) {
      return <span className="hint">渲染期间别关页面；出完片会自动显示结果。</span>
    }
    if (runner.phase === 'result' && runner.result) {
      return (
        <>
          <span className="hint">工程里保留了一份成片，下次可直接下载。</span>
          <button type="button" className="btn btn-sm" onClick={close}>
            关闭
          </button>
        </>
      )
    }
    if (mode === 'preview') {
      return (
        <>
          <span className="hint">{runner.error ? '预览失败可以重试' : '预览用的是工程上次出片的角标设置。'}</span>
          <button type="button" className="btn btn-sm" onClick={close}>
            关闭
          </button>
        </>
      )
    }
    const reason = runner.optionsError
      ? '读不到导出默认设置'
      : submitBlockedReason(runner.draft, runner.problems)
    const hint = runner.checking
      ? '正在检查字幕和角标…'
      : reason
    return (
      <>
        <span className="hint">{hint}</span>
        <button type="button" className="btn btn-sm" onClick={close}>
          取消
        </button>
        <button
          type="button"
          className="btn btn-sm btn-primary"
          disabled={Boolean(reason)}
          title={reason || undefined}
          onClick={runner.submit}
        >
          <Icon name="download" size={14} />
          导出成片
        </button>
      </>
    )
  }

  const subtitle = runner.phase === 'form'
    ? ''
    : runner.phase === 'rendering'
      ? '后端正在拼画面、烧字幕、叠角标'
      : '成片和原片一样长，可以直接下载'

  return (
    <Modal
      open={open}
      onClose={close}
      title={mode === 'preview' ? '预览成片' : '导出成片'}
      subtitle={subtitle}
      width={mode === 'preview' ? 660 : 780}
      footer={footer()}
    >
      {body()}
    </Modal>
  )
}
