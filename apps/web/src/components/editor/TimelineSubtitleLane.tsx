/**
 * 时间轴字幕轨：文字块可以左右拖平移、空白处横向拖出新建、选中后拖两头改长短。
 * 手势在 useSubtitleLaneDrag；这里只负责画。
 */

import {
  percentOfFrame, type SnapTarget, type SubtitleStripBlock,
} from './stripModel'
import { previewFrameOf } from './subtitleModel'
import { useSubtitleLaneDrag, type SubtitleLaneDraft } from './useSubtitleLaneDrag'

export interface TimelineSubtitleLaneProps {
  blocks: SubtitleStripBlock[]
  durationFrames: number
  canOperate: boolean
  selectedId: string | null
  snapTargets: SnapTarget[]
  snapThresholdFrames: number
  onSelectLine: (lineId: string) => void
  onActivateLine: (startFrame: number) => void
  onClearSelection: () => void
  onMoveLine: (lineId: string, deltaFrames: number) => void
  onAddLineRange: (startFrame: number, endFrame: number) => void
  onResizeLine: (lineId: string, edge: 'start' | 'end', frame: number) => void
  /** 框选命中的字幕行（画成选中样子，Delete 一起删）。 */
  marqueeLineIds?: string[]
}

interface SubtitleClipProps {
  block: SubtitleStripBlock
  startFrame: number
  endFrame: number
  durationFrames: number
  selected: boolean
  dragging: boolean
  snapped: boolean
  onActivate: () => void
}

function clipStyle(startFrame: number, endFrame: number, durationFrames: number) {
  return {
    left: `${percentOfFrame(startFrame, durationFrames)}%`,
    width: `calc(${percentOfFrame(endFrame - startFrame, durationFrames)}% - 2px)`,
  }
}

function clipClasses(selected: boolean, dragging: boolean, snapped: boolean) {
  const classes = ['ed-sub-clip']
  if (selected) classes.push('selected')
  if (dragging) classes.push('dragging')
  if (snapped) classes.push('snapped')
  return classes.join(' ')
}

function SubtitleClip(props: SubtitleClipProps) {
  const { block, startFrame, endFrame, durationFrames, selected, dragging, snapped } = props
  const oneLine = block.text.replace(/\n/g, ' ')
  return (
    <span
      className={clipClasses(selected, dragging, snapped)}
      style={clipStyle(startFrame, endFrame, durationFrames)}
      data-line-id={block.key}
      role="button"
      tabIndex={0}
      title={oneLine || '（空文案）'}
      onKeyDown={(event) => {
        if (event.key !== 'Enter' && event.key !== ' ') return
        event.preventDefault()
        props.onActivate()
      }}
    >
      <span className="ed-sub-icon" aria-hidden="true">文<span className="ed-sub-icon-a">A</span></span>
      {block.animated && <span className="ed-tl-anim-mark" title="这条字幕有字幕动画">✦</span>}
      {oneLine !== '' && <span className="ed-sub-text">{oneLine}</span>}
    </span>
  )
}

function previewBounds(block: SubtitleStripBlock, draft: SubtitleLaneDraft | null) {
  if (draft && draft.kind !== 'create' && draft.lineId === block.key) {
    return { startFrame: draft.startFrame, endFrame: draft.endFrame, dragged: true }
  }
  return { startFrame: block.startFrame, endFrame: block.endFrame, dragged: false }
}

interface SubtitleHandlesProps {
  lineId: string
  startFrame: number
  endFrame: number
  durationFrames: number
  snapped: boolean
}

function SubtitleHandles(props: SubtitleHandlesProps) {
  const at = (frame: number) => ({ left: `${percentOfFrame(frame, props.durationFrames)}%` })
  const className = props.snapped ? 'ed-sub-handle snapped' : 'ed-sub-handle'
  return (
    <>
      <span
        className={className}
        style={at(props.startFrame)}
        data-sub-handle="start"
        data-line-id={props.lineId}
        title="拖动改字幕起点"
      />
      <span
        className={className}
        style={at(props.endFrame)}
        data-sub-handle="end"
        data-line-id={props.lineId}
        title="拖动改字幕终点"
      />
    </>
  )
}

export function TimelineSubtitleLane(props: TimelineSubtitleLaneProps) {
  const { blocks, durationFrames, canOperate, selectedId } = props
  const marqueeLineIds = props.marqueeLineIds ?? []
  const drag = useSubtitleLaneDrag({
    blocks,
    snapTargets: props.snapTargets,
    snapThresholdFrames: props.snapThresholdFrames,
    durationFrames,
    selectedId,
    onSelectLine: props.onSelectLine,
    onActivateLine: props.onActivateLine,
    onClearSelection: props.onClearSelection,
    onMoveLine: props.onMoveLine,
    onAddLineRange: props.onAddLineRange,
    onResizeLine: props.onResizeLine,
  })
  const selected = selectedId ? blocks.find((block) => block.key === selectedId) : undefined
  const selectedBounds = selected ? previewBounds(selected, drag.draft) : null
  return (
    <div
      ref={drag.laneRef}
      className="ed-tl-lane subtitle"
      data-lane="subtitle"
      style={{ height: 'var(--tl-sub-h)' }}
      onPointerDown={(event) => {
        if (event.button !== 0) return
        drag.onPointerDown(event)
      }}
      onPointerMove={drag.onPointerMove}
      onPointerUp={drag.onPointerUp}
      onPointerCancel={drag.onPointerCancel}
    >
      <span className="ed-tl-lane-tag">字幕</span>
      {blocks.length === 0 && canOperate && (
        <span className="ed-tl-lane-empty">空白处拖一下，新建一条空白字幕</span>
      )}
      {blocks.map((block) => {
        const bounds = previewBounds(block, drag.draft)
        return (
          <SubtitleClip
            key={block.key}
            block={block}
            startFrame={bounds.startFrame}
            endFrame={bounds.endFrame}
            durationFrames={durationFrames}
            selected={selectedId === block.key || marqueeLineIds.includes(block.key)}
            dragging={bounds.dragged}
            snapped={bounds.dragged && Boolean(drag.draft?.snapped)}
            onActivate={() => {
              props.onSelectLine(block.key)
              props.onActivateLine(previewFrameOf(block.startFrame, block.endFrame))
            }}
          />
        )
      })}
      {drag.draft?.kind === 'create' && (
        <span
          className="ed-sub-draft"
          style={clipStyle(drag.draft.startFrame, drag.draft.endFrame, durationFrames)}
        />
      )}
      {canOperate && selected && selectedBounds && (
        <SubtitleHandles
          lineId={selected.key}
          startFrame={selectedBounds.startFrame}
          endFrame={selectedBounds.endFrame}
          durationFrames={durationFrames}
          snapped={Boolean(drag.draft?.snapped)}
        />
      )}
    </div>
  )
}
