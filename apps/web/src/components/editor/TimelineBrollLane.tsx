/** 时间轴下轨「空镜」：每段一个空镜区间块。拖块移动/拖边修剪由 TimelineStrip 统一处理。 */

import { percentOfFrame, type StripBlock } from './stripModel'

export interface TimelineDraft {
  startFrame: number
  endFrame: number
}

export interface TimelineBrollLaneProps {
  blocks: StripBlock[]
  draft: TimelineDraft | null
  durationFrames: number
  selectedIndex: number
  canOperate: boolean
  /** 框选命中的区间（画成选中样子，Delete 一起删）。 */
  marqueeSegments?: number[]
}

interface ClipProps {
  block: StripBlock
  durationFrames: number
  selected: boolean
  canOperate: boolean
}

function clipClasses(block: StripBlock, selected: boolean): string {
  const classes = ['ed-clip']
  if (block.kept) classes.push('kept')
  if (block.missingAsset) classes.push('missing')
  if (selected) classes.push('sel')
  return classes.join(' ')
}

function ClipTitle(block: StripBlock): string {
  const name = block.kept ? '保留原片' : block.filename || '没选素材'
  const pending = block.missingAsset ? ' · 待选素材，未保存（刷新会丢）' : ''
  return `第 ${block.segmentIndex + 1} 段 · ${block.startFrame}–${block.endFrame} 帧 · ${name}${pending}`
}

/** 区间时长按秒显示，保留一位小数（2.3s）；块太窄时由 CSS 容器查询藏掉。 */
function durationLabel(block: StripBlock): string {
  return `${(block.endSec - block.startSec).toFixed(1)}s`
}

function Clip({ block, durationFrames, selected, canOperate }: ClipProps) {
  const style = {
    left: `${percentOfFrame(block.startFrame, durationFrames)}%`,
    width: `${percentOfFrame(block.endFrame - block.startFrame, durationFrames)}%`,
    ...(block.thumb ? { backgroundImage: `url("${block.thumb}")` } : {}),
  }
  return (
    <div
      className={clipClasses(block, selected)}
      style={style}
      data-seg={block.segmentIndex}
      role="button"
      tabIndex={0}
      title={ClipTitle(block)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') event.preventDefault()
      }}
    >
      <span className="ed-clip-shade" aria-hidden="true" />
      {!block.kept && (
        <>
          <span className="ed-clip-name">{block.filename || '没选素材'}</span>
          <span className="ed-clip-cat">{block.categoryShort || '空镜'}</span>
          {block.loopCount > 1 && (
            <span className="ed-clip-loop" title="素材比区间短，会循环">循环 ×{block.loopCount}</span>
          )}
        </>
      )}
      {block.kept && <span className="ed-clip-name">保留原片</span>}
      <span className="ed-clip-badges">
        {block.missingAsset && (
          <span className="ed-clip-warn" title="还没选素材，这段只在本地、刷新会丢">待选素材·未保存</span>
        )}
        <span className="ed-clip-dur" title="空镜区间时长">{durationLabel(block)}</span>
      </span>
      <span className="ed-clip-no">{block.segmentIndex + 1}</span>
      {canOperate && selected && !block.kept && (
        <>
          <span className="ed-handle left" data-handle="start" data-seg={block.segmentIndex} />
          <span className="ed-handle right" data-handle="end" data-seg={block.segmentIndex} />
        </>
      )}
    </div>
  )
}

function DraftBlock({ draft, durationFrames }: { draft: TimelineDraft; durationFrames: number }) {
  return (
    <span
      className="ed-draft"
      style={{
        left: `${percentOfFrame(draft.startFrame, durationFrames)}%`,
        width: `${percentOfFrame(draft.endFrame - draft.startFrame, durationFrames)}%`,
      }}
    />
  )
}

export function TimelineBrollLane(props: TimelineBrollLaneProps) {
  const { blocks, draft, durationFrames, selectedIndex, canOperate } = props
  const marquee = props.marqueeSegments ?? []
  return (
    <div className="ed-tl-lane broll" data-lane="broll" style={{ height: 'var(--tl-broll-h)' }}>
      <span className="ed-tl-lane-tag">空镜</span>
      {blocks.length === 0 && canOperate && (
        <span className="ed-tl-lane-empty">在这一轨空白处拖一下，新建一段空镜</span>
      )}
      {blocks.map((block) => (
        <Clip
          key={block.key}
          block={block}
          durationFrames={durationFrames}
          selected={block.segmentIndex === selectedIndex
            || marquee.includes(block.segmentIndex)}
          canOperate={canOperate}
        />
      ))}
      {draft && <DraftBlock draft={draft} durationFrames={durationFrames} />}
    </div>
  )
}
