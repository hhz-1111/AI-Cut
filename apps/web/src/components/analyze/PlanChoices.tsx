import type { MatchPlan } from '../../api/types'
import { Icon } from '../ui/Icon'
import { categorySummary } from './facts'

export interface PlanChoicesProps {
  plan: MatchPlan
  onAuto: () => void
  onManual: () => void
  /** 没读到画面字幕：AI 自动配镜没法做，只能手动加空镜。 */
  noScript?: boolean
}

const MANUAL_FACTS = [
  '区间按原片镜头切好，不用自己找时间点',
  '点区间就能翻对应分类的素材',
  '字幕逐条改，改完直接导出',
]

const MANUAL_FACTS_EMPTY = [
  '自己圈出要换空镜的区间',
  '点区间就能翻对应分类的素材',
  '字幕逐条改，改完直接导出',
]

const NO_SCRIPT_FACTS = [
  '这条片子没读到画面字幕',
  '自动配镜暂时用不了',
  '可以自己手动加空镜',
]

function Facts({ items }: { items: string[] }) {
  return (
    <div className="an-facts">
      {items.map((fact) => (
        <div key={fact}>
          <Icon name="check" size={15} />
          <span>{fact}</span>
        </div>
      ))}
    </div>
  )
}

function AutoChoice({ plan, onAuto, noScript }: {
  plan: MatchPlan; onAuto: () => void; noScript: boolean
}) {
  const count = plan.segments.length
  const categories = categorySummary(plan)
  const facts = noScript ? NO_SCRIPT_FACTS : [
    `${count} 段素材全部配好，不会串项目`,
    '会避开别的片子用过的素材',
    '字幕按原片节奏重新生成',
  ]

  return (
    <article className="an-choice an-choice-a">
      <div className="an-ico">
        <Icon name="sparkles" size={24} />
      </div>
      <h3>
        AI 全自动换空镜 <span className="an-rec">推荐</span>
      </h3>
      <p>
        {noScript
          ? '这条片子没读到画面字幕，自动配镜不知道哪里该换空镜。先自己手动加，或者换一条带字幕的源片重新分析。'
          : `系统已经按原片剪辑思路 + 这段文案在说谁/说什么配好了 ${count} 段素材${categories && `：${categories}`}。点一下写入并出片。`}
      </p>
      <Facts items={facts} />
      <div className="an-choice-foot">
        <button
          type="button"
          className="btn btn-primary btn-lg an-choice-btn"
          disabled={count === 0}
          onClick={onAuto}
        >
          直接出片 <Icon name="arrow-right" />
        </button>
        <span className="hint">
          {noScript ? '没读到字幕，暂时用不了' : `已配好 ${count} 段 · 约 10 秒`}
        </span>
      </div>
    </article>
  )
}

function ManualChoice({ plan, onManual }: { plan: MatchPlan; onManual: () => void }) {
  const empty = plan.segments.length === 0
  return (
    <article className="an-choice an-choice-b">
      <div className="an-ico">
        <Icon name="grid" size={24} />
      </div>
      <h3>自己挑空镜</h3>
      <p>
        {empty
          ? '进入精修页，这条片子还没有画好的空镜区间；可以自己圈出要加空镜的位置，旁边还能改字幕。'
          : `进入精修页，${plan.segments.length} 个区间已经画好。点哪段就从它对应的分类素材库里挑，旁边还能改字幕。`}
      </p>
      <Facts items={empty ? MANUAL_FACTS_EMPTY : MANUAL_FACTS} />
      <div className="an-choice-foot">
        <button
          type="button"
          className="btn btn-dark btn-lg an-choice-btn"
          onClick={onManual}
        >
          进入手动编辑 <Icon name="arrow-right" />
        </button>
      </div>
    </article>
  )
}

export function PlanChoices({ plan, onAuto, onManual, noScript = false }: PlanChoicesProps) {
  return (
    <div className="an-choice-grid">
      <AutoChoice plan={plan} onAuto={onAuto} noScript={noScript} />
      <ManualChoice plan={plan} onManual={onManual} />
    </div>
  )
}
