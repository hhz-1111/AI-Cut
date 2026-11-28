import type { EditorController } from '../../hooks/useEditor'
import { isDigitalHumanTimeline } from '../../lib/digitalTimeline'
import { Icon } from '../ui/Icon'
import { MaterialPanel } from './MaterialPanel'
import { MusicLibraryPanel } from './MusicLibraryPanel'
import { SubtitlePanel } from './SubtitlePanel'

function LibraryTab({ editor }: { editor: EditorController }) {
  if (!editor.selectedSegment) {
    return (
      <div className="ed-panel-body">
        <div className="tip">
          <Icon name="info" />
          <span>
            {editor.segments.length === 0
              ? '还没有空镜区间：在空镜轨空白处右键「新建空镜区间」，这里就能选素材了。'
              : '先在时间轴或左侧选一段空镜区间，这里会列出候选素材。'}
          </span>
        </div>
      </div>
    )
  }
  return (
    <MaterialPanel
      project={editor.plan?.plan.project ?? ''}
      segment={editor.selectedSegment}
      sourceAsset={editor.sourceAsset}
      busy={editor.busy !== ''}
      onOpenAll={(keyword) => editor.openPicker(keyword)}
      onUse={editor.chooseMaterial}
      onUnskip={() => editor.unkeepInterval(editor.selectedIndex)}
    />
  )
}

export function EditorPanel({ editor }: { editor: EditorController }) {
  const tab = editor.activeTab
  // 数字人工程的字幕整轨生成：面板标题和「按原片重建」按钮要区别对待。
  const digitalTrack = isDigitalHumanTimeline(editor.project?.timeline)
  // 字幕列表只显示落在空镜区间里的行（数字人工程会在 SubtitlePanel 里跳过过滤）。
  const brollRanges = editor.segments.map((segment) => ({
    startFrame: segment.startFrame,
    endFrame: segment.endFrame,
  }))
  return (
    <aside className="ed-panel">
      <div className="ed-tabs">
        <button type="button" className={tab === 'library' ? 'on' : ''}
          onClick={() => editor.setActiveTab('library')}>
          <Icon name="grid" size={15} />
          空镜库
        </button>
        <button type="button" className={tab === 'subtitles' ? 'on' : ''}
          onClick={() => editor.setActiveTab('subtitles')}>
          <Icon name="subtitle" size={15} />
          字幕
          <span className="n">{editor.draftLines.length}</span>
        </button>
        <button type="button" className={tab === 'music' ? 'on' : ''}
          onClick={() => editor.setActiveTab('music')}>
          <Icon name="volume" size={15} />
          音乐库
        </button>
      </div>
      {tab === 'library' && <LibraryTab editor={editor} />}
      {tab === 'music' && <MusicLibraryPanel />}
      {tab === 'subtitles' && (
        <SubtitlePanel
          mode={editor.mode}
          lines={editor.draftLines}
          fps={editor.fps}
          burnIn={editor.burnIn}
          style={editor.style}
          selectedLineId={editor.selectedSubtitleId}
          selectedLineIds={editor.selectedLineIds}
          onSelectLine={editor.selectSubtitleLine}
          dirty={editor.dirty}
          editedCount={editor.editedCount}
          busy={editor.busy}
          playheadFrame={Math.round(editor.playheadSec * editor.fps)}
          canUndo={editor.canUndoSubtitle}
          canRedo={editor.canRedoSubtitle}
          onUndo={editor.undoSubtitle}
          onRedo={editor.redoSubtitle}
          onToggleBurnIn={editor.toggleBurnIn}
          onStyleChange={editor.updateSubtitleStyle}
          onStyleReset={editor.resetSubtitleStyle}
          onLineAnimationChange={editor.updateSubtitleLineAnimation}
          onLineAnimationClear={editor.clearSubtitleLineAnimation}
          onLineHuaziChange={editor.updateSubtitleLineHuazi}
          onLineHuaziClear={editor.clearSubtitleLineHuazi}
          onLineHighlightsChange={editor.updateSubtitleLineHighlights}
          onLineStyleChange={editor.updateSubtitleLineStyle}
          onTextChange={editor.changeSubtitleText}
          onNudge={editor.nudgeSubtitleStart}
          onSeek={editor.seekSourceFrame}
          onAdd={editor.addSubtitleLine}
          onSplitAtCursor={editor.splitSubtitleAtCursor}
          onMergePrev={editor.mergeSubtitlePrev}
          onDelete={editor.deleteSubtitleLine}
          onSave={editor.saveSubtitles}
          onRebuild={editor.rebuildSubtitles}
          rebuilding={editor.rebuilding}
          digitalTrack={digitalTrack}
          brollRanges={brollRanges}
        />
      )}
    </aside>
  )
}
