import { useEffect, useState } from 'react'
import type { EditorController } from '../../hooks/useEditor'
import { useEditor } from '../../hooks/useEditor'
import { prewarmProjectProxies } from '../../api/client'
import { forgetAnalysis } from '../../lib/analysisTracker'
import { isDigitalHumanTimeline } from '../../lib/digitalTimeline'
import { EditorBanner, EditorEmpty, EditorLoadError, EditorLoading, EditorNotice } from './EditorStates'
import { EditorBody } from './EditorBody'
import { EditorOverlays } from './EditorOverlays'
import { EditorTopBar } from './EditorTopBar'
import { PreviewQualityProvider } from './EditorSettings'
import { usePreviewQuality } from './previewQuality'
import { Icon } from '../ui/Icon'

export interface EditorWorkspaceProps {
  projectId: string
}

/** 字幕是旧流程生成的：文字/样式可能对不上原片，给一个一键重建入口（要确认）。 */
function StaleSubtitleNotice({ editor }: { editor: EditorController }) {
  const [confirming, setConfirming] = useState(false)
  if (!editor.staleSubtitles || editor.rebuilding) return null
  return (
    <div className="ed-notice">
      <Icon name="warning" size={16} />
      <span>
        这条工程的字幕是旧版本生成的（没有样式来源），可能出现文字缺失/字号偏大/颜色不对。
        按原片重建会用源片文案重新生成替换段字幕（<strong>会覆盖手动改过的文字</strong>）。
      </span>
      {confirming ? (
        <>
          <button
            type="button"
            className="btn btn-sm btn-dark"
            onClick={() => { setConfirming(false); void editor.rebuildSubtitles() }}
          >
            确认重建字幕
          </button>
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => setConfirming(false)}>
            取消
          </button>
        </>
      ) : (
        <button type="button" className="btn btn-sm btn-dark" onClick={() => setConfirming(true)}>
          按原片重建字幕
        </button>
      )}
    </div>
  )
}

export function EditorWorkspace({ projectId }: EditorWorkspaceProps) {
  return (
    <PreviewQualityProvider>
      <EditorWorkspaceInner projectId={projectId} />
    </PreviewQualityProvider>
  )
}

function EditorWorkspaceInner({ projectId }: EditorWorkspaceProps) {
  const editor = useEditor(projectId)
  const { quality } = usePreviewQuality()
  const digital = isDigitalHumanTimeline(editor.project?.timeline)
  // 刚分析完、还没 apply 的工程：首屏真正在等的是 apply-plan，代理预热先让路。
  const initialApplyPending = editor.initialApplyPending
  useEffect(() => {
    if (editor.loading || editor.loadError) return
    // 首次进页要同步等 apply-plan（冷缓存量样式约 10~15 秒）：代理预热会起 ffmpeg 转码，
    // 先让路，等 apply 写完时间轴再发，别和它抢 CPU。
    if (editor.busy === 'generate' || initialApplyPending) return
    // 不阻塞打开；代理生成在后台，点到素材时通常已经好了。
    void prewarmProjectProxies(projectId, quality).catch(() => undefined)
  }, [editor.busy, editor.loadError, editor.loading, initialApplyPending, projectId, quality])
  useEffect(() => {
    // 数字人工程不归智能换空镜分析管：把旧的失败/完成气泡清掉。
    if (digital) forgetAnalysis(projectId)
  }, [digital, projectId])
  if (editor.loading) return <EditorLoading />
  if (editor.loadError) return <EditorLoadError message={editor.loadError} onRetry={editor.reload} />
  if (editor.mode === 'empty') return <EditorEmpty projectId={projectId} />
  const planHasNoSegments = editor.mode === 'plan'
    && (editor.plan?.plan.segments.length ?? 0) === 0
    && editor.segments.length === 0
  return (
    <div className="ed-page">
      <EditorTopBar editor={editor} projectId={projectId} />
      <div className="ed-content">
        <StaleSubtitleNotice editor={editor} />
        {editor.banner && (
          <EditorBanner text={editor.banner} onReload={editor.reload} onClose={editor.dismissBanner} />
        )}
        {editor.busy === 'generate' && (
          <div className="ed-notice">
            <Icon name="sparkles" size={16} />
            <span>正在生成初始空镜和字幕…生成完就能拖边界、拆合区间了。</span>
          </div>
        )}
        {editor.mode === 'timeline' && !digital && (
          <EditorNotice projectId={projectId} variant="no-plan" />
        )}
        {planHasNoSegments && !digital && (
          <EditorNotice projectId={projectId} variant="no-segments" />
        )}
        <EditorBody editor={editor} />
      </div>
      <EditorOverlays editor={editor} projectId={projectId} />
    </div>
  )
}
