/** 数字人气口处理卡：检查、试听、应用、恢复；只在 Fish 音频下出现。 */

import { useEffect, useState } from 'react'

import {
  analyzeBreath, applyBreath, getBreath, resetBreath,
  type BreathMode, type BreathView,
} from '../../api/clientDigitalHumanBreath'
import { getDigitalHumanTask, type DigitalHumanTask } from '../../api/clientDigitalHuman'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import { formatDuration } from '../../lib/format'
import { Icon } from '../ui/Icon'
import { BreathTimeline } from './BreathTimeline'
import '../../styles/breath.css'

const MODES: { value: BreathMode; label: string }[] = [
  { value: 'light', label: '轻' },
  { value: 'normal', label: '中' },
  { value: 'strong', label: '重' },
]

interface BreathPanelProps {
  task: DigitalHumanTask
  disabled?: boolean
  onTaskChange: (task: DigitalHumanTask) => void
}

type Busy = 'load' | 'analyze' | 'apply' | 'reset' | null

export function BreathPanel({ task, disabled, onTaskChange }: BreathPanelProps) {
  const [view, setView] = useState<BreathView | null>(null)
  const [mode, setMode] = useState<BreathMode>('normal')
  const [busy, setBusy] = useState<Busy>('load')
  const [error, setError] = useState('')

  useEffect(() => {
    let alive = true
    setBusy('load')
    getBreath(task.id)
      .then((data) => {
        if (!alive) return
        setView(data)
        setMode(data.mode || 'normal')
      })
      .catch((exc) => { if (alive) setError(describeError(exc)) })
      .finally(() => { if (alive) setBusy(null) })
    return () => { alive = false }
  }, [task.id])

  const locked = Boolean(disabled) || busy !== null
  const applied = view?.applied ?? false
  const canAnalyze = !locked && !applied
  const canApply = !locked && Boolean(view) && view!.status === 'ready'
    && view!.cuts.length > 0

  async function run(action: Busy, work: () => Promise<BreathView>) {
    setBusy(action)
    setError('')
    try {
      const data = await work()
      setView(data)
      setMode(data.mode || mode)
      if (data.status === 'applied' || data.status === 'none') {
        onTaskChange(await getDigitalHumanTask(task.id))
      }
    } catch (exc) {
      const text = describeError(exc)
      setError(text)
      toast('error', text)
    } finally {
      setBusy(null)
    }
  }

  async function analyze() {
    await run('analyze', () => analyzeBreath(task.id, mode))
  }

  function changeMode(next: BreathMode) {
    setMode(next)
    if (view?.status === 'ready' && canAnalyze) {
      void run('analyze', () => analyzeBreath(task.id, next))
    }
  }

  async function apply() {
    await run('apply', () => applyBreath(task.id, mode))
    if (!error) toast('ok', '已剪气口，可以直接生成数字人')
  }

  async function reset() {
    await run('reset', () => resetBreath(task.id))
    if (!error) toast('ok', '已恢复原始音频')
  }

  return (
    <section className="dh-breath">
      <header className="dh-breath-head">
        <span className="dh-breath-badge"><Icon name="volume" size={15} /></span>
        <div className="dh-breath-title">
          <strong>气口处理</strong>
          <small>可选 · 只剪长停顿，不改文案</small>
        </div>
        {view?.status === 'applied' && <span className="dh-breath-done">已应用</span>}
      </header>

      {busy === 'load' ? (
        <p className="dh-breath-hint">正在读取气口结果…</p>
      ) : !view || view.status === 'none' ? (
        <div className="dh-breath-empty">
          <p>检测长停顿和换气，把不自然的空白剪短；不会动字，也不会自动提交飞影。</p>
          <div className="dh-breath-actions">
            <ModePicker value={mode} disabled={!canAnalyze} onChange={changeMode} />
            <button type="button" className="btn btn-sm btn-primary"
                    disabled={!canAnalyze} onClick={() => void analyze()}>
              {busy === 'analyze' ? '正在检查…' : '检查气口'}
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="dh-breath-summary">
            <b>检测到 {view.cut_count} 段长停顿</b>
            <span>原始 {formatDuration(view.original_sec)} → 处理后 {formatDuration(view.processed_sec)}</span>
            <em>可缩短 {view.saved_sec.toFixed(1)}s</em>
          </div>
          <BreathTimeline originalSec={view.original_sec}
                          processedSec={view.processed_sec}
                          waveform={view.waveform}
                          processedWaveform={view.processed_waveform}
                          cuts={view.cuts} />
          <div className="dh-breath-actions">
            <ModePicker value={mode} disabled={!canAnalyze} onChange={changeMode} />
            {!applied && (
              <button type="button" className="btn btn-sm btn-primary"
                      disabled={!canApply} onClick={() => void apply()}>
                {busy === 'apply' ? '正在应用…' : '应用剪气口'}
              </button>
            )}
            <button type="button" className="btn btn-sm btn-ghost"
                    disabled={!canAnalyze} onClick={() => void analyze()}>
              重新检查
            </button>
            {applied && (
              <button type="button" className="btn btn-sm btn-ghost"
                      disabled={locked} onClick={() => void reset()}>
                {busy === 'reset' ? '恢复中…' : '恢复原始'}
              </button>
            )}
          </div>
          {view.cuts.length > 0 && (
            <audio className="dh-breath-audio" controls preload="metadata"
                   src={view.preview_audio_url} />
          )}
          {applied && <p className="dh-breath-hint">已剪气口，音频已确认；现在直接点下面生成数字人。</p>}
        </>
      )}

      {view?.status === 'failed' && (
        <p className="dh-breath-error">检查失败，请重试。</p>
      )}
      {error && <p className="dh-breath-error">{error}</p>}
    </section>
  )
}

function ModePicker({ value, disabled, onChange }: {
  value: BreathMode
  disabled: boolean
  onChange: (mode: BreathMode) => void
}) {
  return (
    <span className="dh-breath-modes" role="group" aria-label="气口强度">
      {MODES.map((item) => (
        <button key={item.value} type="button"
                className={value === item.value ? 'on' : ''}
                disabled={disabled} onClick={() => onChange(item.value)}>
          {item.label}
        </button>
      ))}
    </span>
  )
}
