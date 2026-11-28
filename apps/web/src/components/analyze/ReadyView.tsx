import type { MatchPlan, ProjectDetail } from '../../api/types'
import { navigate } from '../../router'
import { EmptyState } from '../ui/EmptyState'
import { Icon } from '../ui/Icon'
import { AnalyzeTopBar } from './AnalyzeTopBar'
import { analysisElapsedText } from './facts'
import { PlanChoices } from './PlanChoices'
import { PlanSummary } from './PlanSummary'
import { ReadyHead } from './ReadyHead'

export interface ReadyViewProps {
  project: ProjectDetail
  plan: MatchPlan
  onReanalyze: () => void
  onSwitchProject: (projectId: string) => void
  /** 分析因为「没读到画面字幕」失败：按 0 段结果排版，但绝不谎称识别成功。 */
  noScript?: boolean
}

export function ReadyView({
  project, plan, onReanalyze, onSwitchProject, noScript = false,
}: ReadyViewProps) {
  const empty = plan.segments.length === 0

  return (
    <div className="app">
      <AnalyzeTopBar
        title={project.title}
        subtitle={noScript ? '没读到画面字幕' : '分析完成'}
        right={
          <>
            <span className={noScript ? 'chip chip-c5' : 'chip chip-c3'}>
              <Icon name={noScript ? 'warning' : 'check'} size={12} />
              {noScript ? '没读到画面字幕' : '分析完成'}
            </span>
            <button type="button" className="btn btn-sm" onClick={onReanalyze}>
              <Icon name="refresh" />
              重新分析
            </button>
          </>
        }
      />
      <div className="wrap">
        {noScript ? <NoScriptNotice /> : <ReadyHead plan={plan} onSwitchProject={onSwitchProject} />}
        {plan.warnings && plan.warnings.length > 0 && (
          <div className="an-warn" role="status">
            <Icon name="warning" size={14} />
            <span>{plan.warnings.join('；')}</span>
          </div>
        )}
        <PlanSummary plan={plan} />
        {empty && <EmptyChoiceCard noScript={noScript} />}
        <PlanChoices
          plan={plan}
          noScript={noScript}
          onAuto={() => navigate(`#/p/${project.id}/auto`)}
          onManual={() => navigate(`#/p/${project.id}/edit`)}
        />
        <div className="an-ready-foot">
          {noScript ? (
            <>
              <span>没读到字幕，这次没有生成方案</span>
              <span className="muted">失败记录留着，刷新不会自动重跑；要重跑点「重新分析」</span>
            </>
          ) : (
            <>
              <span>{analysisElapsedText(plan)}</span>
              <span className="muted">方案只在这台浏览器保存 6 小时，刷新不用重跑</span>
            </>
          )}
        </div>
      </div>
    </div>
  )
}

function NoScriptNotice() {
  return (
    <div className="an-warn" role="status">
      <Icon name="warning" size={14} />
      <span>
        这条片子没读到画面字幕（没烧字幕、字幕太小，或者模型空回），没法自动判断哪里该换空镜。
        可以点下面「自己挑空镜 → 进入手动编辑」自己圈空镜，或者换一条带字幕的源片重新分析。
      </span>
    </div>
  )
}

function EmptyChoiceCard({ noScript }: { noScript: boolean }) {
  return (
    <div className="card an-empty-card">
      <EmptyState
        icon="info"
        title={noScript ? '没读到画面字幕，自动配镜没有结果' : '没找到该换的旧空镜'}
        hint={noScript
          ? '这条片子没读到画面字幕，所以是 0 段空镜。可以自己挑空镜手动加，或者换一条带字幕的源片重新分析。'
          : '这条片子可能整体都是口播，没有可以替换的画面。可以点下面「自己挑空镜」自己圈要加空镜的位置，或者换一条片子重新分析。'}
      >
        <a className="btn btn-sm" href="#/">
          回首页
        </a>
      </EmptyState>
    </div>
  )
}
