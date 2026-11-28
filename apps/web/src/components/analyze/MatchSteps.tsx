import { ANALYZE_STEPS } from '../../lib/job'
import { Icon } from '../ui/Icon'

const STEP_HINTS = [
  '找可以换的空镜段',
  '识别原片字幕',
  '判断是哪门课',
  '给每段贴思路',
  '按分类挑素材',
]

export interface MatchStepsProps {
  current: number
}

export function MatchSteps({ current }: MatchStepsProps) {
  return (
    <div className="an-steps">
      {ANALYZE_STEPS.map((step, index) => (
        <div
          key={step}
          className={[
            'an-step',
            index < current ? 'done' : '',
            index === current ? 'active' : '',
          ]
            .filter(Boolean)
            .join(' ')}
        >
          <span className="an-step-dot">
            {index < current ? <Icon name="check" size={13} /> : null}
            {index === current ? <span className="dot-live" /> : null}
          </span>
          <span className="an-step-st">
            {step}
            <small>
              {index < current ? '已完成' : null}
              {index === current ? STEP_HINTS[index] : null}
              {index > current ? '等待中' : null}
            </small>
          </span>
        </div>
      ))}
    </div>
  )
}
