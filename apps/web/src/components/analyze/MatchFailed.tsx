import { useState } from 'react'
import type { ProjectDetail } from '../../api/types'
import { useLibrary } from '../../hooks/useLibrary'
import { Icon } from '../ui/Icon'
import { AnalyzeTopBar } from './AnalyzeTopBar'

const CONFIG_HINT = /key|mimo/i
/** 素材库一条空镜都没有：这不是"分析失败"，是缺输入，给个去上传的入口。 */
const EMPTY_LIBRARY = /暂无空镜/

function EmptyLibraryActions({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="an-failed-actions">
      <span className="muted tiny">上传空镜后回到这条片子，点「重新分析」就行。</span>
      <div className="an-failed-buttons">
        <a className="btn btn-sm" href="#/library">
          <Icon name="folder" />
          去素材库上传空镜
        </a>
        <button type="button" className="btn btn-primary" onClick={onRetry}>
          <Icon name="refresh" />
          重新分析
        </button>
        <a className="btn btn-ghost" href="#/">
          回首页
        </a>
      </div>
    </div>
  )
}

export interface MatchFailedProps {
  project: ProjectDetail
  message: string
  onRetry: () => void
  onRetryWithProject: (projectId: string) => void
}

interface PickerProps {
  value: string
  onChange: (projectId: string) => void
}

/** 只负责选项目；"重新分析"统一由底下的主按钮做（选了项目就带上项目重跑）。 */
function ProjectPicker({ value, onChange }: PickerProps) {
  const { overview, error } = useLibrary()
  const projectIds = overview?.projects.map((item) => item.id) ?? []
  const placeholder = projectIds.length > 0 ? '换一个项目试试' : error ? '项目列表读不到' : '选一个项目'

  return (
    <div className="an-failed-switch">
      <span className="muted tiny">认错项目了？</span>
      <span className="an-select-wrap">
        <select
          value={value}
          onChange={(event) => onChange(event.target.value)}
          disabled={projectIds.length === 0}
          aria-label="选择项目"
        >
          <option value="">{placeholder}</option>
          {projectIds.map((id) => (
            <option key={id} value={id}>
              {id}
            </option>
          ))}
        </select>
        <Icon name="chevron-down" />
      </span>
    </div>
  )
}

export function MatchFailed({ project, message, onRetry, onRetryWithProject }: MatchFailedProps) {
  // 选了项目就按项目重跑；没选就是普通重新分析。不再放两个按钮（旧的橙色
  // 「重新分析」不看下拉选择，用户选了项目点它等于没选）。
  const [picked, setPicked] = useState('')
  const retry = () => {
    if (picked) onRetryWithProject(picked)
    else onRetry()
  }
  return (
    <div className="app">
      <AnalyzeTopBar
        title={project.title}
        subtitle="分析没跑成"
        right={<span className="chip chip-c5">分析失败</span>}
      />
      <div className="wrap an-analyze-wrap">
        <section className="card an-failed-card">
          <div className="an-failed-head">
            <span className="an-failed-icon">
              <Icon name="warning" size={22} />
            </span>
            <div>
              <h2>分析没跑成</h2>
              <p className="muted">下面是后端给的说明，换个项目或处理完问题再试。</p>
            </div>
          </div>
          <p className="an-failed-msg">{message}</p>
          {CONFIG_HINT.test(message) && (
            <div className="tip">
              <Icon name="info" />
              <span>这是后端环境没配好，让管理员检查一下分析配置（多模态模型 key）。</span>
            </div>
          )}
          {EMPTY_LIBRARY.test(message) ? (
            <EmptyLibraryActions onRetry={onRetry} />
          ) : (
            <div className="an-failed-actions">
              <ProjectPicker value={picked} onChange={setPicked} />
              <div className="an-failed-buttons">
                <button type="button" className="btn btn-primary" onClick={retry}>
                  <Icon name="refresh" />
                  {picked ? '换这个项目重新分析' : '重新分析'}
                </button>
                <a className="btn btn-ghost" href="#/">
                  回首页
                </a>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
