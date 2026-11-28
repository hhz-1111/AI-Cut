import { useState, type CSSProperties } from 'react'
import { mediaThumbUrl } from '../../api/client'
import type { MatchPlan } from '../../api/types'
import { useMediaVersions } from '../../hooks/useMediaVersions'
import { formatDuration, formatTimecode } from '../../lib/format'
import { timelineBlocks, type TimelineBlock } from './facts'

const TICK_COUNT = 5

function blockClass(block: TimelineBlock, selected: number | null): string {
  const classes = ['an-tl', block.kind]
  if (block.kind === 'broll' && block.segmentIndex === selected) classes.push('sel')
  return classes.join(' ')
}

function blockStyle(block: TimelineBlock, index: number,
                    mediaVersions: Record<string, string>): CSSProperties {
  const style: CSSProperties = { flex: `${block.endSec - block.startSec} 1 0` }
  if (block.kind !== 'broll') return style
  style.backgroundPosition = `${(index * 20) % 100}% 50%`
  if (block.thumbAssetId) {
    style.backgroundImage = `url("${mediaThumbUrl(
      block.thumbAssetId, 1, 320, mediaVersions[block.thumbAssetId])}")`
  }
  return style
}

export interface PlanTimelineProps {
  plan: MatchPlan
}

function ReadingLine({ reading }: { reading: NonNullable<MatchPlan['segments'][number]['reading']> }) {
  const categories = reading.categories?.length
    ? ` → 推荐 ${reading.categories.join(' / ')}`
    : ''
  return (
    <div className="an-seg-reading">
      <span className="an-reading-tag">文案理解</span>
      说「{reading.subject}」· 在讲「{reading.intent}」{categories}
      {reading.reason && <span className="muted">（{reading.reason}）</span>}
    </div>
  )
}

export function PlanTimeline({ plan }: PlanTimelineProps) {
  const [selected, setSelected] = useState<number | null>(null)
  const blocks = timelineBlocks(plan)
  const mediaVersions = useMediaVersions(
    blocks.flatMap((block) => (block.thumbAssetId ? [block.thumbAssetId] : [])),
  )
  const ticks = Array.from({ length: TICK_COUNT + 1 }, (_, index) =>
    (plan.total_sec * index) / TICK_COUNT,
  )
  const segment = selected === null ? null : plan.segments[selected]

  return (
    <div>
      <div className="an-timeline">
        {blocks.map((block, index) => (
          <div
            key={`${block.kind}-${index}`}
            className={blockClass(block, selected)}
            style={blockStyle(block, index, mediaVersions)}
            title={block.label}
            onClick={
              block.kind === 'broll' && block.segmentIndex !== undefined
                ? () => setSelected(block.segmentIndex ?? null)
                : undefined
            }
          >
            {block.label && <span>{block.label}</span>}
          </div>
        ))}
      </div>
      <div className="an-ruler">
        {ticks.map((tick) => (
          <span key={tick}>{formatDuration(tick)}</span>
        ))}
      </div>
      {segment && (
        <div className="an-seg-detail">
          <b>
            第 {(selected ?? 0) + 1} 段 · {segment.category || segment.category_short}
          </b>
          <span>
            {' '}
            {formatTimecode(segment.start_sec)}–{formatTimecode(segment.end_sec)}
          </span>
          {segment.scene && <span className="muted"> · 原片画面：{segment.scene}</span>}
          {segment.reading?.subject && <ReadingLine reading={segment.reading} />}
          {segment.picks?.[0]?.why && (
            <div className="an-seg-why">挑它的理由：{segment.picks[0].why}</div>
          )}
          {segment.script && (
            <div className="an-seg-script">这一段在说：「{segment.script}」</div>
          )}
        </div>
      )}
    </div>
  )
}
