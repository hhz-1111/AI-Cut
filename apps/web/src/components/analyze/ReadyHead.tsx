import type { MatchPlan } from '../../api/types'
import { useLibrary } from '../../hooks/useLibrary'
import { Icon } from '../ui/Icon'

export interface ReadyHeadProps {
  plan: MatchPlan
  onSwitchProject: (projectId: string) => void
}

function badgeOf(name: string): string {
  return name.trim().slice(0, 1) || '项'
}

export function ReadyHead({ plan, onSwitchProject }: ReadyHeadProps) {
  const { overview, error } = useLibrary()
  const others = (overview?.projects ?? []).filter((item) => item.id !== plan.project)

  return (
    <div className="an-ready-head">
      <div className="an-ready-title">
        <div className="an-project-badge">{badgeOf(plan.project)}</div>
        <div>
          <h2>
            {plan.project}
            <span className="an-verify">
              <Icon name="check" size={12} />
              项目已识别
            </span>
          </h2>
          <p>依据文案里的「{plan.project}」认出 · 素材只会从这个项目的库里挑</p>
        </div>
      </div>
      {others.length > 0 && (
        <div className="an-switch">
          <span className="muted tiny">认错了？</span>
          <span className="an-select-wrap">
            <select
              value=""
              aria-label="换成其他项目重新分析"
              onChange={(event) => {
                if (event.target.value) onSwitchProject(event.target.value)
              }}
            >
              <option value="">换成其他项目</option>
              {others.map((item) => (
                <option key={item.id} value={item.id}>
                  换成 {item.id}
                </option>
              ))}
            </select>
            <Icon name="chevron-down" />
          </span>
        </div>
      )}
      {others.length === 0 && error && (
        <span className="muted tiny">项目列表读不到：{error}</span>
      )}
    </div>
  )
}
