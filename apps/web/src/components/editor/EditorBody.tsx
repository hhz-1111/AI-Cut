import { useCallback, useEffect, useMemo, useState } from 'react'
import type { EditorController } from '../../hooks/useEditor'
import type { Clip } from '../../api/typesClips'
import type { CompositePreview } from './CompositePhone'
import { EditorLayout } from './EditorLayout'
import { EditorPanel } from './EditorPanel'
import { canSplitAt } from './intervalEdit'
import { PlayerBar } from './PlayerBar'
import { SegmentList } from './SegmentList'
import { TimelineStrip } from './TimelineStrip'
import { usePreviewQuality } from './previewQuality'
import { usePreviewAss } from './usePreviewAss'
import { useClipEdit } from './useClipEdit'
import { useReviewKeys, useReviewMarks } from './useReviewKeys'
import { EditorAudioProvider } from './useEditorAudio'
import { VideoStage } from './VideoStage'
import { useFilmPlayback, type ClipMap, type FilmPlayback } from './useFilmPlayback'
import { isDigitalHumanTimeline } from '../../lib/digitalTimeline'
import { toast } from '../../lib/toast'

export interface EditorBodyProps {
  editor: EditorController
}

/** 选段（行）→ 原片定位到段首，不自动播放。 */
function pick(editor: EditorController, film: FilmPlayback, index: number) {
  editor.selectSegment(index)
  const segment = editor.segments[index]
  if (!segment) return
  film.seek(segment.startSec)
}

const PREVIEW_KEY = 'cut.timeline.previewAxis'

/** 编辑页主体：业务状态全在这里，布局交给 EditorLayout（左/中/右/时间轴四区）。 */
export function EditorBody({ editor }: EditorBodyProps) {
  const canvas = editor.project?.timeline.canvas
  const canvasAspect = canvas && canvas.w > 0 && canvas.h > 0 ? canvas.w / canvas.h : 9 / 16
  const durationSec = editor.fps > 0 ? editor.durationFrames / editor.fps : 0
  // 首次进页在等 apply-plan（冷缓存量样式约 10~15 秒）：右栏素材列表和时间轴的缩略图/
  // 波形先不挂，把 CPU 让给 apply；apply 结束后照原样挂出来。
  const initialApplyPending = editor.initialApplyPending
  const queuedApply = editor.busy === 'generate' || initialApplyPending
  // 数字人工程整轨预览新字幕；智能换空镜工程为假，下面所有新分支都不走。
  const digitalTrack = isDigitalHumanTimeline(editor.project?.timeline)
  // 模式 A 的时间轴第 0 帧 = 源片第 in_frame 帧；预览/播放头统一用时间轴秒，
  // 源片 seek 的偏移在 useFilmPlayback 里加。
  const rawInFrame = Number(editor.project?.timeline.base?.in_frame ?? 0)
  const sourceStartSec = editor.fps > 0 && Number.isFinite(rawInFrame)
    ? rawInFrame / editor.fps : 0
  const clipEdit = useClipEdit(editor.project, editor.applyProject)
  // 有切点时成片帧要先查 clips 换成源片帧；老工程没有 clips 传 null，行为一个字不变
  const clipMap: ClipMap | null = useMemo(() => {
    const raw = editor.project?.timeline.base?.clips
    if (!Array.isArray(raw) || raw.length === 0) return null
    return { fps: editor.fps, clips: raw as Clip[] }
  }, [editor.fps, editor.project?.timeline.base])
  const film = useFilmPlayback(editor.sourceAsset, sourceStartSec, durationSec, clipMap)
  const { quality } = usePreviewQuality()
  const selectAndSeek = (index: number) => pick(editor, film, index)
  const playheadFrame = Math.round(Math.min(film.currentSec, durationSec) * editor.fps)
  const previewSec = film.previewSec
  const displaySec = film.displaySec
  // 预览层用 floor 判帧：round 会在空镜结尾多半帧/少半帧，露一帧原片。
  const playFrame = Math.floor(Math.min(displaySec, durationSec) * editor.fps + 1e-6)
  // 播放时 React state 是按 30Hz 往上写的，可能比 video 真正在画的帧慢一拍；
  // 直接读 video.currentTime 算当前段，切空镜/段与段之间就不会先画一帧上一段画面。
  const liveSec = film.playing && previewSec === null
    ? (film.liveTimelineSec() ?? displaySec) : displaySec
  const activeFrame = film.playing && previewSec === null
    ? Math.round(Math.min(liveSec, durationSec) * editor.fps) : playFrame
  const liveFrame = (frame: number) => editor.intervals.find((interval) =>
    !interval.kept && interval.assetId
    && frame >= interval.startFrame && frame < interval.endFrame,
  )
  // 进空镜提前一帧切（否则源片先画出空镜第一帧）；出空镜/空镜之间不提前，
  // 免得下一段素材早出现一帧（用户看到的"跳帧"）。
  const activeInterval = liveFrame(activeFrame) ?? liveFrame(activeFrame + 1)
  const previewPlayFrame = activeInterval
    ? Math.max(activeFrame, activeInterval.startFrame)
    : playFrame
  const previewFrame = previewSec === null ? null : Math.round(previewSec * editor.fps)
  const [previewEnabled, setPreviewEnabled] = useState(() => {
    if (typeof window === 'undefined') return true
    return window.localStorage.getItem(PREVIEW_KEY) !== '0'
  })
  const [snapEnabled, setSnapEnabled] = useState(true)

  useEffect(() => {
    // 预览轴默认开；用户关掉后记住，下次打开保持。
    window.localStorage.setItem(PREVIEW_KEY, previewEnabled ? '1' : '0')
    if (!previewEnabled) film.clearPreview()
  }, [film.clearPreview, previewEnabled])

  useEffect(() => {
    editor.reportPlayhead(film.currentSec)
  }, [editor.reportPlayhead, film.currentSec])

  useEffect(() => {
    if (editor.seekFrame === null) return
    film.seek(editor.seekFrame / editor.fps)
    editor.clearSeekFrame()
  }, [editor.clearSeekFrame, editor.fps, editor.seekFrame, film.seek])

  const splitFrame = previewFrame ?? playheadFrame
  const canSplit = editor.intervals.some((interval) => canSplitAt(interval, splitFrame))
  // 有分析方案（plan）和只有源片、没方案（timeline）都能操作区间；没源片才只读。
  const canOperate = editor.mode !== 'empty'
  const canRestore = canOperate && Boolean(editor.plan)
  const active = activeInterval
  const activeIndex = active ? editor.intervals.indexOf(active) : -1
  // 选中和播放头是两件事：以前这里会把 selectedIndex 强制拉回播放头所在区间，导致
  // 播放头在空镜1里时点空镜2又被拽回去（用户 2026-11-26）。选中只跟用户点击走。

  // 预览只挂当前 + 下一条，双缓冲；队列从播放头往后排，第一次进空镜前也能先预载。
  const brollAssets = useMemo(
    () => [...new Set(editor.intervals
      .filter((item) => !item.kept && item.assetId && item.endFrame > playheadFrame)
      .map((item) => item.assetId))],
    [editor.intervals, playheadFrame],
  )
  const selected = editor.selectedSegment
  const previewSegment = activeIndex >= 0 ? editor.segments[activeIndex] ?? null : null
  const segmentStartFrame = previewSegment ? previewSegment.startFrame : 0
  const segmentEndFrame = previewSegment ? previewSegment.endFrame : 0
  const synced = Boolean(previewSegment) && previewPlayFrame >= segmentStartFrame
    && previewPlayFrame < segmentEndFrame
  const subtitleFrame = synced ? previewPlayFrame : segmentStartFrame
  const currentLine = previewSegment && !previewSegment.kept && editor.burnIn
    ? editor.draftLines.find(
      (line) => subtitleFrame >= line.start_frame && subtitleFrame < line.end_frame,
    ) ?? null
    : null
  const currentSubtitle = currentLine?.text ?? ''
  // 数字人工程字幕是整轨的：基础段（不在空镜区间里）也要按当前显示帧找这一行。
  const trackLine = digitalTrack && editor.burnIn
    ? editor.draftLines.find(
      (line) => activeFrame >= line.start_frame && activeFrame < line.end_frame,
    ) ?? null
    : null
  const trackSubtitle = trackLine?.text ?? ''
  const composite: CompositePreview | null = previewSegment
    ? {
      assetId: previewSegment.assetId ?? '',
      srcInFrame: previewSegment.srcInFrame ?? 0,
      startSec: previewSegment.startSec,
      endSec: previewSegment.endSec,
      kept: previewSegment.kept,
      missing: previewSegment.missingAsset,
      subtitle: currentSubtitle,
      subtitleHighlights: currentLine?.highlight,
      subtitleStartFrame: currentLine?.start_frame,
      subtitleEndFrame: currentLine?.end_frame,
      synced,
    }
    : null

  // 数字人工程字幕铺满整条轴，预览时间跟显示秒走；智能换空镜仍按段内/段首算。
  const subtitleTimeSec = digitalTrack
    ? displaySec
    : !composite ? 0 : synced ? displaySec : composite.startSec
  const subtitlePlaying = digitalTrack
    ? film.playing && previewSec === null
    : synced && film.playing && previewSec === null
  const previewBody = useMemo(() => {
    if (!editor.burnIn) return null
    const width = canvas?.w ?? 1080
    const height = canvas?.h ?? 1920
    if (width <= 0 || height <= 0) return null
    // 只有被空镜盖住的段才烧字幕（后端按这个范围过滤）；数字人工程整轨都烧。
    const brollRanges = editor.intervals
      .filter((interval) => !interval.kept)
      .map((interval) => [interval.startFrame, interval.endFrame])
    return {
      subtitles: {
        enabled: true,
        // 草稿行原样送给后端：**逐行 override 要不要生效由后端按 style_source 判断**
        // （subtitle_track 那一份规则，预览和出片共用）。以前前端在这里先删掉
        // 非手调行的 override，导致预览和出片对同一份草稿看到的大小/颜色不一样。
        lines: editor.draftLines,
        style: editor.style,
        style_source: editor.styleEdited ? { kind: 'manual' } : editor.styleSource,
      },
      canvas: { w: width, h: height },
      fps: String(editor.fps),
      broll_ranges: brollRanges,
      digital_track: digitalTrack,
    }
    // 故意不把 playhead/播放时间放进来：悬停时间轴、播放中每帧变化不该触发 ASS 重算。
    // 整行特效的"附近优先"预烘以后单独做节流请求，不和字幕内容混在一起。
  }, [canvas?.h, canvas?.w, digitalTrack, editor.burnIn, editor.draftLines, editor.fps,
      editor.intervals, editor.style, editor.styleEdited, editor.styleSource])
  const previewKey = useMemo(
    () => (previewBody ? JSON.stringify({ body: previewBody, quality }) : ''),
    [previewBody, quality])
  const preview = usePreviewAss(previewBody, previewKey, quality)

  const subtitleTab = editor.activeTab === 'subtitles'
  // 音乐库 tab 或有选中音频片段时，撤销/重做作用于音频栈；否则还是字幕/区间老逻辑
  const audioStep = editor.activeTab === 'music' || editor.audio.selectedId !== null
  const canUndoStep = editor.busy === '' && (audioStep
    ? editor.audio.canUndo
    : subtitleTab ? editor.canUndoSubtitle : editor.canUndo)
  const canRedoStep = editor.busy === '' && (audioStep
    ? editor.audio.canRedo
    : subtitleTab ? editor.canRedoSubtitle : editor.canRedo)
  const undoStep = audioStep ? editor.audio.undo : subtitleTab ? editor.undoSubtitle : editor.undo
  const redoStep = audioStep ? editor.audio.redo : subtitleTab ? editor.redoSubtitle : editor.redo
  const focusSubtitles = () => {
    if (editor.activeTab !== 'subtitles') editor.setActiveTab('subtitles')
  }
  const seekFrameTo = useCallback((frame: number) => {
    film.seek(frame / editor.fps)
  }, [editor.fps, film.seek])

  const showPreviewFrame = useCallback((frame: number | null) => {
    if (!previewEnabled) return
    if (frame === null) film.clearPreview()
    else film.seekPreview(frame / editor.fps)
  }, [editor.fps, film.clearPreview, film.seekPreview, previewEnabled])

  const selectLine = (frame: number) => {
    focusSubtitles()
    editor.seekSourceFrame(frame)
  }
  const moveLine = (lineId: string, deltaFrames: number) => {
    focusSubtitles()
    editor.moveSubtitleLine(lineId, deltaFrames)
  }
  const addLineRange = (startFrame: number, endFrame: number) => {
    focusSubtitles()
    editor.addSubtitleLineRange(startFrame, endFrame)
  }
  const deleteLine = (lineId: string) => {
    focusSubtitles()
    editor.deleteSubtitleLine(lineId)
  }
  const resizeLine = (lineId: string, edge: 'start' | 'end', frame: number) => {
    focusSubtitles()
    editor.resizeSubtitleLine(lineId, edge, frame)
  }
  const selectSegmentOnly = (index: number) => editor.selectSegment(index)
  const chooseMaterial = (index: number) => {
    // 打开大选择器时不预填搜索词；分类筛选仍然按当前段来。
    editor.openPicker('', index)
  }
  // 上一段/下一段：跳到相邻空镜区间并停在段首，不自动播放。
  const stepSegment = (direction: -1 | 1) => {
    if (editor.segments.length === 0) return
    const current = editor.segments.findIndex((segment) => segment.index === editor.selectedIndex)
    const base = current >= 0 ? current : 0
    const next = Math.min(Math.max(base + direction, 0), editor.segments.length - 1)
    selectAndSeek(editor.segments[next].index)
  }

  // ============ 审核台：只存浏览器，不写服务端 ============
  const review = useReviewMarks(editor.project?.id ?? '', editor.segments)
  const passSelectedSegment = () => {
    const segment = editor.selectedSegment
    if (!segment) return
    review.mark(segment)
    const next = review.nextUnreviewed(editor.selectedIndex)
    if (next === null) {
      toast('ok', '这一段已通过，后面没有未审核的段了')
      return
    }
    selectAndSeek(next)
  }
  // 先切到「空镜库」看候选，已经在空镜库时再按一次 Enter 打开大选择器。
  const openMaterialForSelected = () => {
    if (!editor.selectedSegment) return
    if (editor.activeTab !== 'library') {
      editor.setActiveTab('library')
      return
    }
    chooseMaterial(editor.selectedIndex)
  }
  useReviewKeys({
    enabled: editor.busy === '' && !editor.picker && !editor.historyOpen && !editor.output,
    segments: editor.segments,
    selectedIndex: editor.selectedIndex,
    selectedSegment: editor.selectedSegment,
    onSelect: selectAndSeek,
    onPass: passSelectedSegment,
    onOpenMaterial: openMaterialForSelected,
  })

  const lists = editor.segments.length > 0 ? (
    <SegmentList
      segments={editor.segments}
      busy={editor.busy !== ''}
      canOperate={canOperate}
      canRestore={canRestore}
      mergeEnabled={editor.mergeEnabled}
      selectedIndex={editor.selectedIndex}
      playheadFrame={playheadFrame}
      reviewedCount={review.reviewedCount}
      isReviewed={review.isReviewed}
      onToggleReviewed={review.toggle}
      onSelect={selectAndSeek}
      onSplit={(index) => editor.splitAt(index, playheadFrame)}
      onMerge={editor.mergeNext}
      onDelete={editor.deleteInterval}
      onKeep={editor.keepInterval}
      onUnkeep={editor.unkeepInterval}
      onRestore={editor.restoreIntervalAi}
      onChooseMaterial={chooseMaterial}
      canDetectSubtitles={Boolean(editor.sourceAsset) && !digitalTrack}
      detectingIndex={editor.detectingIndex}
      onDetectSubtitles={editor.requestDetectSubtitles}
    />
  ) : null

  const stage = (
    <div className="ed-stage-wrap">
      <VideoStage
        segment={previewSegment ?? selected}
        segmentCount={editor.segments.length}
        sourceAsset={editor.sourceAsset}
        film={film}
        composite={composite}
        brollAssets={brollAssets}
        segments={editor.segments}
        previewSec={previewSec}
        subtitleStyle={editor.style}
        subtitleLineAnimation={currentLine?.animation ?? null}
        digitalTrack={digitalTrack}
        trackSubtitle={trackSubtitle}
        trackStartFrame={trackLine?.start_frame ?? 0}
        trackEndFrame={trackLine?.end_frame ?? 0}
        trackAnimation={trackLine?.animation ?? null}
        trackHighlights={trackLine?.highlight}
        subtitleFps={editor.fps}
        subtitleAss={preview.ass}
        subtitleTextures={preview.textures}
        subtitleHuazi={preview.huazi}
        subtitleEffects={preview.effects}
        subtitleEffectsPending={preview.effectsPending}
        subtitleCanvas={editor.project?.timeline.canvas}
        subtitleTimeSec={subtitleTimeSec}
        subtitlePlaying={subtitlePlaying}
        subtitleLiveTime={() => film.liveTimelineSec()}
      />
      <PlayerBar
        fps={editor.fps}
        durationFrames={editor.durationFrames}
        playheadFrame={playheadFrame}
        playing={film.playing}
        onTogglePlay={film.toggle}
        onStepSegment={stepSegment}
        onSeekFrame={seekFrameTo}
      />
    </div>
  )

  const dock = (
    <TimelineStrip
      blocks={editor.blocks}
      subtitles={editor.draftLines}
      fps={editor.fps}
      durationFrames={editor.durationFrames}
      sourceAsset={editor.sourceAsset}
      canvasAspect={canvasAspect}
      selectedIndex={editor.selectedIndex}
      playheadFrame={playheadFrame}
      playing={film.playing}
      canOperate={canOperate}
      canSplit={canSplit}
      previewEnabled={previewEnabled}
      previewFrame={previewFrame}
      snapEnabled={snapEnabled}
      canDetectSubtitles={Boolean(editor.sourceAsset) && !digitalTrack}
      detectingIndex={editor.detectingIndex}
      onDetectSubtitles={editor.requestDetectSubtitles}
      canReselectRange={editor.busy === ''}
      onReselectRange={editor.openReselectRange}
      onSeekFrame={seekFrameTo}
      onPreviewFrame={showPreviewFrame}
      onTogglePlay={film.toggle}
      onSelect={selectSegmentOnly}
      onSplit={(frame) => editor.splitAtPlayhead(frame ?? playheadFrame)}
      onBoundaryStart={editor.beginBoundaryDrag}
      onBoundaryPreview={editor.previewBoundary}
      onBoundaryCommit={editor.commitBoundary}
      onMoveStart={editor.beginMove}
      onMovePreview={editor.previewMove}
      onMoveCommit={editor.commitMove}
      onAddRange={editor.addRange}
      onSeekLine={selectLine}
      selectedLineId={editor.selectedSubtitleId}
      onSelectLine={editor.selectSubtitleLine}
      onClearLineSelection={() => editor.selectSubtitleLine(null)}
      /** 框选到的字幕行交给右栏（多选展示/批量改样式）。 */
      onMarqueeLines={editor.setSelectedLineIds}
      onMoveLine={moveLine}
      onAddLineRange={addLineRange}
      onResizeLine={resizeLine}
      onDeleteLine={deleteLine}
      onDeleteLines={editor.deleteSubtitleLines}
      onDeleteInterval={editor.deleteInterval}
      onNudgeInterval={editor.nudgeInterval}
      onChooseMaterial={chooseMaterial}
      onKeep={editor.keepInterval}
      onUnkeep={editor.unkeepInterval}
      onRestore={editor.restoreIntervalAi}
      onMerge={editor.mergeNext}
      onSplitSegment={(index, frame) => editor.splitAt(index, frame)}
      onTogglePreview={() => setPreviewEnabled((value) => !value)}
      onToggleSnap={() => setSnapEnabled((value) => !value)}
      canUndo={canUndoStep}
      canRedo={canRedoStep}
      onUndo={undoStep}
      onRedo={redoStep}
      clips={clipEdit.clips}
      clipMap={clipMap}
      onTrimSource={(side, frame) => {
        if (side === 'head') void clipEdit.removeRange(0, frame)
        else void clipEdit.removeRange(frame, editor.durationFrames)
      }}
      onDeleteSourceRange={(startFrame, endFrame) => {
        void clipEdit.removeRange(startFrame, endFrame)
      }}
      clipSaving={clipEdit.saving}
      shiftPrompt={clipEdit.prompt}
      onShiftSubtitles={() => { void clipEdit.shiftSubtitles() }}
      onDismissShift={clipEdit.dismissPrompt}
    />
  )

  return (
    <EditorAudioProvider audio={editor.audio}>
      <EditorLayout
        left={lists}
        stage={stage}
        panel={queuedApply ? <aside className="ed-panel" /> : <EditorPanel editor={editor} />}
        dock={queuedApply ? <div className="ed-card ed-tl-card" /> : dock}
      />
    </EditorAudioProvider>
  )
}
