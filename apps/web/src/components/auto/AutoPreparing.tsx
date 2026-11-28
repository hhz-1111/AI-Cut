import { Icon } from '../ui/Icon'
import { Spinner } from '../ui/Spinner'

export interface AutoPreparingProps {
  progress: number
  message: string
}

export function AutoPreparing({ progress, message }: AutoPreparingProps) {
  return (
    <section className="au-progress">
      <div className="au-ap-head">
        <b>正在准备分析结果</b>
        <span>{progress}%</span>
      </div>
      <div className="progress-track">
        <div className="progress-fill" style={{ width: `${progress}%` }} />
      </div>
      <div className="au-prepare-line">
        <Spinner />
        <span>{message || '正在提交分析任务…'}</span>
      </div>
      <div className="tip">
        <Icon name="info" />
        <span>
          这台浏览器里没有这条片子的分析结果，正在当场跑一遍。同一个文件通常命中磁盘缓存，几秒就好；
          分析完会直接接着出片。
        </span>
      </div>
    </section>
  )
}
