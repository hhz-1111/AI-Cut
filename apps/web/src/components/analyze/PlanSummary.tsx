import type { MatchPlan } from '../../api/types'
import { formatDuration } from '../../lib/format'
import { planStats, sliceStats } from './facts'
import { PlanTimeline } from './PlanTimeline'

export interface PlanSummaryProps {
  plan: MatchPlan
}

function SliceLine({ plan }: { plan: MatchPlan }) {
  const slices = sliceStats(plan)
  if (!slices) return null
  return (
    <p className="muted tiny" style={{ margin: '2px 0 10px' }}>
      原片 {slices.sourceCount} 段空镜区间 → 切成 {slices.segmentCount} 段（平均 {slices.avgLines} 句、最长 {slices.maxLines} 句）
    </p>
  )
}

export function PlanSummary({ plan }: PlanSummaryProps) {
  const stats = planStats(plan)

  return (
    <section className="card an-summary-card">
      <div className="an-tl-head">
        <h3>空镜切分结果</h3>
        <span className="muted tiny">按原片的真实镜头边界切，不是按句子均分</span>
      </div>
      <SliceLine plan={plan} />
      <PlanTimeline plan={plan} />
      <dl className="an-stats">
        <div className="an-stat">
          <dt>片子时长</dt>
          <dd>
            {formatDuration(stats.totalSec)}
            <small>{plan.total_frames} 帧</small>
          </dd>
        </div>
        <div className="an-stat">
          <dt>需要换的空镜</dt>
          <dd>
            {stats.segmentCount}
            <small>段</small>
          </dd>
        </div>
        <div className="an-stat">
          <dt>空镜总时长</dt>
          <dd>
            {stats.replacementSec.toFixed(1)}
            <small>秒</small>
          </dd>
        </div>
        <div className="an-stat">
          <dt>占比</dt>
          <dd>
            {stats.ratioPercent}
            <small>%</small>
          </dd>
        </div>
      </dl>
    </section>
  )
}
