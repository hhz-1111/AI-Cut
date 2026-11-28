/** 音频草稿卡：试听、重新生成、下载；确认后由创作页提交飞影。 */

import type { CSSProperties } from 'react'
import { digitalHumanAudioUrl, type DigitalHumanTask } from '../../api/clientDigitalHuman'
import { formatDuration } from '../../lib/format'
import { BreathPanel } from './BreathPanel'
import { Icon } from '../ui/Icon'

export type AudioBusy = 'audio' | 'approve' | 'generate' | null

export interface FishAudioDraftProps {
  task: DigitalHumanTask
  busy: AudioBusy
  /** 文案/音色已经改过：这份音频对应的是旧内容，先重新生成再确认。 */
  blocked?: boolean
  onRegenerate: () => void
  onSubmit: () => void
  onTaskChange: (task: DigitalHumanTask) => void
}

const S: Record<string, CSSProperties> = {
  card: {
    display: 'flex', flexDirection: 'column', gap: 10, padding: '12px',
    border: '1px solid var(--line)', borderRadius: 'var(--r-sm)',
    background: 'var(--surface)', boxShadow: 'var(--shadow-1)',
  },
  head: { display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 },
  badge: {
    width: 30, height: 30, borderRadius: 'var(--r-sm)', flex: 'none',
    display: 'grid', placeItems: 'center',
    background: 'var(--brand-soft)', color: 'var(--danger)',
  },
  copy: { minWidth: 0, flex: 1 },
  title: { fontSize: 12.5, fontWeight: 600 },
  meta: { display: 'block', marginTop: 2, fontSize: 11, color: 'var(--ink-3)' },
  player: { width: '100%', height: 36 },
  foot: { display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' },
  hint: { fontSize: 11.5, color: 'var(--ink-3)', flex: 1, minWidth: 160 },
  warn: { fontSize: 11.5, color: 'var(--amber)', flex: 1, minWidth: 160 },
  ok: {
    flex: 1, minWidth: 160, display: 'inline-flex', alignItems: 'center', gap: 4,
    fontSize: 11.5, color: 'var(--green)',
  },
}

function durationText(task: DigitalHumanTask): string {
  const head = task.audio_duration_sec ? `时长 ${formatDuration(task.audio_duration_sec)}` : '音频已生成'
  const voice = task.fish_voice_title ? ` · ${task.fish_voice_title}` : ''
  return `${head}${voice}`
}

export function FishAudioDraft({ task, busy, blocked, onRegenerate, onSubmit, onTaskChange }: FishAudioDraftProps) {
  const approved = task.audio_status === 'approved'
  const idle = busy === null
  const submitDisabled = !idle || Boolean(blocked)
  return (
    <section style={S.card}>
      <div style={S.head}>
        <span style={S.badge}><Icon name="volume" size={15} /></span>
        <div style={S.copy}>
          <strong style={S.title}>已生成音频</strong>
          <small style={S.meta}>{durationText(task)}</small>
        </div>
        <button type="button" className="btn btn-sm btn-ghost" disabled={!idle}
                onClick={onRegenerate}>
          {busy === 'audio' ? '处理中…' : '重新生成'}
        </button>
        <a className="btn btn-sm btn-ghost" download={`${task.title || '数字人音频'}.mp3`}
           href={digitalHumanAudioUrl(task.id)}>
          <Icon name="download" size={15} />下载
        </a>
      </div>
      <audio controls preload="metadata" src={digitalHumanAudioUrl(task.id)} style={S.player} />
      <BreathPanel task={task} disabled={!idle || Boolean(blocked)} onTaskChange={onTaskChange} />
      <div style={S.foot}>
        {blocked ? (
          <span style={S.warn}>文案或音色改过了：先点「重新生成」，这份音频是旧内容的。</span>
        ) : approved ? (
          <span style={S.ok}><Icon name="check" size={13} />音频已确认</span>
        ) : (
          <span style={S.hint}>先试听一遍；没问题再生成数字人，确认后不能改音频。</span>
        )}
        <button type="button" className="btn btn-primary" disabled={submitDisabled}
                onClick={onSubmit}>
          {busy ? '处理中…' : approved ? '生成数字人' : '音频没问题，生成数字人'}
        </button>
      </div>
    </section>
  )
}
