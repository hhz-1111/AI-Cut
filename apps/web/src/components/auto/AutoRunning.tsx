import { Icon } from '../ui/Icon'
import { Spinner } from '../ui/Spinner'
import type { AutoStage } from './useAutoRun'

export interface AutoRunningProps {
  stage: AutoStage
}

export function AutoRunning({ stage }: AutoRunningProps) {
  const text = stage === 'rendering' ? '正在渲染成片…' : '正在写入空镜和字幕…'

  return (
    <div className="au-grid">
      <div className="au-stage">
        <div className="au-stage-loading">
          <Spinner />
          <span>{text}</span>
        </div>
      </div>
      <div className="au-side">
        <section className="au-running-card">
          <h2>正在出片</h2>
          <p className="muted">写入方案后会自动渲染成片，别关掉这个页面。一般几秒到十几秒。</p>
          <div className="tip">
            <Icon name="info" />
            <span>成片好了会直接出现在左边；现在这套是按分析结果自动换空镜。</span>
          </div>
        </section>
      </div>
    </div>
  )
}
