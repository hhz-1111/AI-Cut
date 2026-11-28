/** 数字人 P2 AI 空镜方案弹窗：只展示数字人自己的排空镜结果。 */

import { useEffect, useState } from 'react'

import {
  applyDigitalHumanBroll, getDigitalHumanBroll, planDigitalHumanBroll,
  type BrollPlan, type BrollSegment,
} from '../../api/clientDigitalHumanBroll'
import { describeError } from '../../lib/errors'
import { formatDuration } from '../../lib/format'
import { navigate } from '../../router'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'
import '../../styles/aiBroll.css'

const ROLE_LABEL: Record<string, string> = {
  pain: '痛点', benefit: '利益点', outdoor: '户外运动', teacher: '课程/老师',
  student: '素人练习', assistant: '助教',
}

interface AiBrollDialogProps {
  taskId: string
  open: boolean
  onClose: () => void
}

export function AiBrollDialog({ taskId, open, onClose }: AiBrollDialogProps) {
  const [plan, setPlan] = useState<BrollPlan | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [applying, setApplying] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    let alive = true
    setLoading(true)
    setError('')
    getDigitalHumanBroll(taskId)
      .then((data) => { if (alive) setPlan(data) })
      .catch((exc) => { if (alive) setError(describeError(exc)) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [open, taskId])

  async function regenerate() {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      setPlan(await planDigitalHumanBroll(taskId))
    } catch (exc) {
      setError(describeError(exc))
    } finally {
      setBusy(false)
    }
  }

  async function apply() {
    if (applying) return
    setApplying(true)
    setError('')
    try {
      const result = await applyDigitalHumanBroll(taskId)
      navigate(result.editor_href)
      onClose()
    } catch (exc) {
      setError(describeError(exc))
    } finally {
      setApplying(false)
    }
  }

  const ready = plan?.status === 'ready'
  const face = Math.round((plan?.face_ratio ?? 0) * 1000) / 10
  const broll = Math.round((plan?.broll_ratio ?? 0) * 1000) / 10
  // 老方案没有 planner 字段，当时就是规则版；有 MIMO 结果时才显示大模型。
  const planner = plan?.planner === 'mimo' ? 'MIMO 大模型' : '规则兜底'

  return (
    <Modal open={open} onClose={onClose} width={780}
           title="AI 空镜 · 按文案排空镜"
           subtitle="按文案语义排空镜：有 MIMO 用大模型判断，没有就用规则兜底。">
      {loading ? (
        <div className="ai-broll-loading"><Icon name="clock" size={16} />正在读取方案…</div>
      ) : !ready ? (
        <div className="ai-broll-empty">
          <Icon name="film" size={30} />
          <h4>还没生成空镜方案</h4>
          <p>只读取这条任务的文案和素材库，不会重新提交飞影，也不会动智能换空镜。</p>
          {error && <p className="ai-broll-error">{error}</p>}
          <button type="button" className="btn btn-primary" disabled={busy}
                  onClick={() => void regenerate()}>
            {busy ? '正在排空镜…' : '生成空镜方案'}
          </button>
        </div>
      ) : (
        <>
          <div className="ai-broll-stats">
            <Stat label="项目" value={plan?.project_name || plan?.project_id || '—'} />
            <Stat label="排法" value={planner} />
            <Stat label="总时长" value={formatDuration(plan?.original_sec ?? 0)} />
            <Stat label="空镜" value={`${plan?.segments.length ?? 0} 段 / ${broll}%`} />
            <Stat label="真人" value={`${face}%`}
                  warn={face < 50 || face > 60} />
          </div>
          <div className="ai-broll-bars">
            <div className="ai-broll-bar">
              <i className="broll" style={{ width: `${broll}%` }} />
            </div>
            <span>空镜 {broll}% · 真人 {face}%</span>
          </div>
          {face < 50 || face > 60 ? (
            <p className="ai-broll-warn">
              真人比例 {face}% 不在 50–60% 目标内；这是当前文案/素材的结果，不硬凑。
            </p>
          ) : null}
          <div className="ai-broll-list">
            {(plan?.segments ?? []).map((segment, index) => (
              <SegmentRow key={`${segment.start_sec}-${index}`} segment={segment} />
            ))}
          </div>
          {(plan?.warnings ?? []).length > 0 && (
            <ul className="ai-broll-warnings">
              {plan?.warnings.map((warning) => <li key={warning}>{warning}</li>)}
            </ul>
          )}
          {error && <p className="ai-broll-error">{error}</p>}
          <div className="ai-broll-foot">
            <span>只生成方案，不会重新提交飞影；应用后在编辑器里整轨预览新字幕。</span>
            <div className="ai-broll-foot-actions">
              <button type="button" className="btn" disabled={busy}
                      onClick={() => void regenerate()}>
                {busy ? '正在重新生成…' : '重新生成方案'}
              </button>
              <button type="button" className="btn btn-primary" disabled={applying}
                      onClick={() => void apply()}>
                {applying ? '正在建工程…' : '应用到工程'}
              </button>
            </div>
          </div>
        </>
      )}
    </Modal>
  )
}

function Stat({ label, value, warn }: { label: string; value: string; warn?: boolean }) {
  return (
    <div className={`ai-broll-stat${warn ? ' warn' : ''}`}>
      <span>{label}</span><b>{value}</b>
    </div>
  )
}

function SegmentRow({ segment }: { segment: BrollSegment }) {
  const role = ROLE_LABEL[segment.role] || segment.role
  return (
    <div className="ai-broll-row">
      <span className="ai-broll-time">{segment.start_sec.toFixed(2)}–{segment.end_sec.toFixed(2)}s</span>
      <div className="ai-broll-copy">
        <p>{segment.text}</p>
        <small>分类：{segment.category || '未分类'}{role ? ` · ${role}` : ''}</small>
        {segment.reason && <p className="ai-broll-reason">理由：{segment.reason}</p>}
      </div>
      <code title={segment.asset_id}>{shortAssetId(segment.asset_id)}</code>
    </div>
  )
}

/** 素材 id 是长 hash，弹窗里只露尾段，完整值放 title。 */
function shortAssetId(assetId: string): string {
  if (!assetId) return '无素材'
  return assetId.length > 12 ? `…${assetId.slice(-10)}` : assetId
}
