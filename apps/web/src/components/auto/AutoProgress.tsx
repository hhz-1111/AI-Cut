import type { ApplyPlanResult, RenderResult } from '../../api/types'
import type { AutoStage } from './useAutoRun'

type StepState = 'done' | 'active' | 'pending'

export interface AutoProgressProps {
  stage: AutoStage
  apply: ApplyPlanResult | null
  render: RenderResult | null
  elapsedSec: number
  /** 出片 job 当前的阶段文案（写入方案 / 重建字幕 / 渲染 x/y 帧） */
  message?: string
}

function stepState(index: number, stage: AutoStage, apply: boolean, render: boolean): StepState {
  if (index === 0) {
    if (apply) return 'done'
    return stage === 'applying' ? 'active' : 'pending'
  }
  if (index === 1) {
    if (render) return 'done'
    return stage === 'rendering' ? 'active' : 'pending'
  }
  return stage === 'done' ? 'done' : 'pending'
}

function barWidth(state: StepState): string {
  if (state === 'done') return '100%'
  if (state === 'active') return '55%'
  return '0%'
}

export function AutoProgress({ stage, apply, render, elapsedSec, message }: AutoProgressProps) {
  const headText =
    stage === 'done'
      ? `一共用了 ${elapsedSec.toFixed(1)} 秒`
      : stage === 'failed'
        ? '已中断'
        : message || '处理中…'
  const labels = [
    apply
      ? `写入 ${apply.brolls} 段空镜 + ${apply.subtitle_lines} 条字幕`
      : stage === 'applying'
        ? '正在写入空镜和字幕…'
        : '写入空镜和字幕',
    render
      ? `渲染 ${render.frames} 帧`
      : stage === 'rendering'
        ? '正在渲染画面…'
        : '渲染画面',
    stage === 'done' ? '生成成片' : '生成成片',
  ]
  const states = [
    stepState(0, stage, Boolean(apply), Boolean(render)),
    stepState(1, stage, Boolean(apply), Boolean(render)),
    stepState(2, stage, Boolean(apply), Boolean(render)),
  ]

  return (
    <section className="au-progress">
      <div className="au-ap-head">
        <b>一键出片</b>
        <span>{headText}</span>
      </div>
      <div className="au-steps">
        {states.map((state, index) => (
          <div key={index} className={['au-step', state].join(' ')}>
            <div className="au-bar">
              <i style={{ width: barWidth(state) }} />
            </div>
            <span>{labels[index]}</span>
          </div>
        ))}
      </div>
    </section>
  )
}
