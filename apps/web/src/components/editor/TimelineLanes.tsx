/**
 * 时间轴的轨道区：标尺 + 六轨（字幕/空镜/原片/原声/BGM/音效）+ 播放头 + 吸附线 + 预览轴 + 框选。
 * 从 TimelineStrip 拆出来（那个文件只留手势、快捷键、工具条装配），一行只干一件事。
 * 轨道内容按帧占百分比，缩放只改 canvasWidth，所有轨道共用同一个横向滚动容器。
 */

import type { PointerEvent } from 'react'
import type { Clip } from '../../api/typesClips'
import {
  percentOfFrame, type SnapTarget, type StripBlock, type SubtitleStripBlock,
} from './stripModel'
import { TimelineAudioLane } from './TimelineAudioLane'
import { TimelineAudioTracks } from './TimelineAudioTracks'
import { TimelineBrollLane } from './TimelineBrollLane'
import { TimelinePlayhead } from './TimelinePlayhead'
import { TimelineRuler } from './TimelineRuler'
import { TimelineSourceLane } from './TimelineSourceLane'
import { TimelineSubtitleLane } from './TimelineSubtitleLane'
import { TimelineTrackIcons } from './TimelineTrackIcons'
import type { ClipMap } from './useFilmPlayback'
import type { MarqueeSelection, TimelineMarquee } from './useTimelineMarquee'
import type { TimelineDrag } from './useTimelineDrag'
import type { TimelineViewportV2 } from './timelineViewport'

/** 原片缩略图按这个高度换算一格一格铺。 */
const SOURCE_LANE_HEIGHT = 64

export interface TimelineLanesProps {
  view: TimelineViewportV2
  blocks: StripBlock[]
  subtitleBlocks: SubtitleStripBlock[]
  sourceAsset: string
  canvasAspect: number
  fps: number
  durationFrames: number
  /** 渲染总帧数（≥ 片长）：轨道百分比/标尺用它，片尾之后的空白也算进去。 */
  renderFrames: number
  /** 片子那一截的像素宽：原片缩略图/波形只铺到这里。 */
  filmWidth: number
  playheadFrame: number
  selectedIndex: number
  activeIndex: number
  selectedLineId: string | null
  canOperate: boolean
  previewEnabled: boolean
  previewFrame: number | null
  activeTargets: SnapTarget[]
  snapThresholdFrames: number
  shownSnap: number | null
  drag: TimelineDrag
  marquee: TimelineMarquee
  marqueeSelection: MarqueeSelection | null
  clips: Clip[]
  clipMap: ClipMap | null
  onPointerMove: (event: PointerEvent<HTMLDivElement>) => void
  onContextMenu: (event: React.MouseEvent<HTMLDivElement>) => void
  onClearPreview: () => void
  onSeekFrame: (frame: number) => void
  onPlayheadSnap: (frame: number | null) => void
  onSelectLine: (lineId: string) => void
  onActivateLine: (startFrame: number) => void
  onClearSelection: () => void
  onMoveLine: (lineId: string, deltaFrames: number) => void
  onAddLineRange: (startFrame: number, endFrame: number) => void
  onResizeLine: (lineId: string, edge: 'start' | 'end', frame: number) => void
}

const MARQUEE_BOX = {
  position: 'absolute' as const,
  border: '1px dashed var(--brand-line)',
  background: 'var(--brand-soft)',
  opacity: 0.6,
  pointerEvents: 'none' as const,
  zIndex: 6,
}

export function TimelineLanes(props: TimelineLanesProps) {
  const {
    view, blocks, subtitleBlocks, sourceAsset, canvasAspect, fps, durationFrames,
    renderFrames, filmWidth,
    playheadFrame, selectedIndex, activeIndex, selectedLineId, canOperate, previewEnabled,
    previewFrame, activeTargets, snapThresholdFrames, shownSnap, drag, marquee,
    marqueeSelection, clips, clipMap,
  } = props
  const playheadLeft = renderFrames > 0 ? percentOfFrame(playheadFrame, renderFrames) : 0
  const previewLeft = previewFrame !== null && renderFrames > 0
    ? percentOfFrame(previewFrame, renderFrames)
    : 0
  const snapLeft = shownSnap !== null && renderFrames > 0
    ? percentOfFrame(shownSnap, renderFrames)
    : 0
  // 片尾之后是"空白时间轴"：铺一层弱化底纹并画片尾线，轨道底色还在下面铺满
  const afterFilm = renderFrames > durationFrames

  return (
    <div className="ed-tl-main">
      <TimelineTrackIcons />
      <div ref={view.scrollRef} className="ed-tl-scroll">
        <div ref={view.contentRef} className="ed-tl-canvas" style={{ width: view.canvasWidth }}>
          <div
            ref={drag.trackRef}
            className={canOperate ? 'ed-tl-track editing' : 'ed-tl-track'}
            onPointerDownCapture={(event) => {
              // 捕获阶段先问框选：空白处按下归框选，块/手柄/播放头照旧走下面的手势
              if (marquee.onPointerDown(event)) event.stopPropagation()
            }}
            onPointerDown={(event) => {
              // 右键留给菜单：不定位、不拖段
              if (event.button !== 0) return
              props.onClearPreview()
              drag.onPointerDown(event)
            }}
            onPointerMove={(event) => {
              marquee.onPointerMove(event)
              props.onPointerMove(event)
            }}
            onPointerUp={(event) => {
              marquee.onPointerUp(event)
              drag.onPointerUp(event)
            }}
            onPointerCancel={() => {
              marquee.onPointerCancel()
              drag.onPointerCancel()
            }}
            onPointerLeave={props.onClearPreview}
            onContextMenu={props.onContextMenu}
            onDoubleClick={drag.onDoubleClick}
          >
            <TimelineRuler
              durationFrames={durationFrames}
              renderFrames={renderFrames}
              fps={fps}
              pxPerFrame={view.pxPerFrame}
            />
            <TimelineSubtitleLane
              blocks={subtitleBlocks}
              durationFrames={renderFrames}
              canOperate={canOperate}
              selectedId={selectedLineId}
              snapTargets={activeTargets}
              snapThresholdFrames={snapThresholdFrames}
              onSelectLine={props.onSelectLine}
              onActivateLine={props.onActivateLine}
              onClearSelection={props.onClearSelection}
              onMoveLine={props.onMoveLine}
              onAddLineRange={props.onAddLineRange}
              onResizeLine={props.onResizeLine}
              marqueeLineIds={marqueeSelection?.lines}
            />
            <TimelineBrollLane
              blocks={blocks}
              draft={drag.draft}
              durationFrames={renderFrames}
              selectedIndex={selectedIndex}
              canOperate={canOperate}
              marqueeSegments={marqueeSelection?.segments}
            />
            <TimelineSourceLane
              blocks={blocks}
              sourceAsset={sourceAsset}
              durationFrames={durationFrames}
              fps={fps}
              heightPx={SOURCE_LANE_HEIGHT}
              aspect={canvasAspect}
              activeIndex={activeIndex}
              selectedIndex={selectedIndex}
              clips={clips}
              clipMap={clipMap}
              filmWidthPx={filmWidth}
            />
            <TimelineAudioLane
              assetId={sourceAsset}
              durationFrames={durationFrames}
              filmWidth={filmWidth}
            />
            <TimelineAudioTracks
              fps={fps}
              durationFrames={durationFrames}
              pxPerFrame={view.pxPerFrame}
              frameAtClientX={view.frameAtClientX}
            />
            {afterFilm && (
              <span
                aria-hidden="true"
                title="片尾之后的空白时间轴"
                style={{
                  position: 'absolute', top: 'var(--tl-ruler-h)', bottom: 0,
                  left: filmWidth, right: 0,
                  pointerEvents: 'none', zIndex: 2,
                  borderLeft: '1px solid var(--ink-4)',
                  background: 'repeating-linear-gradient(135deg,'
                    + ' rgba(255,255,255,.022) 0 6px, transparent 6px 12px)',
                }}
              />
            )}
            <TimelinePlayhead
              leftPercent={playheadLeft}
              frameAtClientX={view.frameAtClientX}
              snapTargets={activeTargets}
              snapThresholdFrames={snapThresholdFrames}
              onSnapFrame={props.onPlayheadSnap}
              onSeekFrame={props.onSeekFrame}
            />
            {marquee.rect && (
              <span
                style={{
                  ...MARQUEE_BOX,
                  left: marquee.rect.left,
                  top: marquee.rect.top,
                  width: marquee.rect.width,
                  height: marquee.rect.height,
                }}
              />
            )}
            {shownSnap !== null && (
              <span className="ed-snap-line" style={{ left: `${snapLeft}%` }} aria-hidden="true" />
            )}
            {previewEnabled && previewFrame !== null && (
              <span className="ed-preview-axis" style={{ left: `${previewLeft}%` }}
                aria-hidden="true" />
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
