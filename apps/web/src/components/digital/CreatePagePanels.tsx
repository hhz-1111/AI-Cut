/** 数字人创作页的展示块：形象侧栏、驱动切换、音色来源、文案框、生成行、提交提示。 */

import type { CSSProperties } from 'react'
import type { DigitalHumanTask } from '../../api/clientDigitalHuman'
import { Icon } from '../ui/Icon'
import type { AudioBusy } from './FishAudioDraft'

export type DriverKind = 'text' | 'audio'

export const MAX_CHARS = 500
export const MIN_CHARS = 30
export const MAX_SEC = 120
/** 正常口播约 4.4 字/秒，跟首页/飞影的估算口径一致。 */
export const CHARS_PER_SEC = 4.4
// 飞影不给形象封面：和首页同一套占位色。业务数据，不是主题色。
const AVATAR_BG = 'linear-gradient(150deg,#f7e6d6,#eed2ba)'

const S: Record<string, CSSProperties> = {
  grid: { display: 'grid', gridTemplateColumns: 'minmax(240px,320px) minmax(0,1fr)', gap: 22, alignItems: 'start' },
  col: { display: 'flex', flexDirection: 'column', gap: 14, minWidth: 0 },
  avatarBox: { aspectRatio: '1 / 1', borderRadius: 'var(--r-md)', display: 'grid', placeItems: 'center', border: '1px solid var(--line)', overflow: 'hidden', background: AVATAR_BG },
  avatarIc: { width: '52%', height: '52%', borderRadius: '50%', display: 'grid', placeItems: 'center', background: 'var(--surface)', opacity: 0.72, color: 'var(--ink-4)' },
  nameRow: { display: 'flex', alignItems: 'center', gap: 8, marginTop: 12, minWidth: 0 },
  name: { fontSize: 14, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' },
  info: { display: 'grid', gridTemplateColumns: '56px minmax(0,1fr)', gap: '6px 10px', marginTop: 12, fontSize: 11.5 },
  infoLabel: { color: 'var(--ink-3)' },
  label: { fontSize: 11.5, fontWeight: 600, color: 'var(--ink-2)', flex: 'none' },
  option: { height: 32, padding: '0 12px', borderRadius: 'var(--r-sm)', flex: 'none', border: '1px solid var(--line)', background: 'var(--surface)', fontSize: 12.5, color: 'var(--ink-2)' },
  optionOn: { height: 32, padding: '0 12px', borderRadius: 'var(--r-sm)', flex: 'none', border: '1px solid var(--brand-line)', background: 'var(--brand-soft)', fontSize: 12.5, fontWeight: 600, color: 'var(--danger)' },
  textarea: { width: '100%', height: 180, resize: 'vertical', padding: '10px 12px', lineHeight: 1.65, fontFamily: 'inherit', fontSize: 13 },
  counter: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginTop: 6, fontSize: 11.5, color: 'var(--ink-3)' },
  danger: { color: 'var(--danger)' },
  submitted: { display: 'flex', alignItems: 'center', gap: 12, padding: 16, border: '1px solid var(--green-soft)', borderRadius: 'var(--r-sm)', background: 'var(--green-soft)' },
  submitIc: { width: 34, height: 34, borderRadius: '50%', flex: 'none', display: 'grid', placeItems: 'center', background: 'var(--surface)', color: 'var(--green)' },
}

export const CREATE_GRID = S.grid
export const CREATE_COL = S.col

export function AvatarSide({ title, coverUrl }: { title: string; coverUrl: string }) {
  return (
    <div>
      <span style={coverUrl
        ? { ...S.avatarBox, backgroundImage: `url(${coverUrl})`, backgroundSize: 'cover', backgroundPosition: 'center' }
        : S.avatarBox}>
        {!coverUrl && <span style={S.avatarIc}><Icon name="user" size={44} /></span>}
      </span>
      <div style={S.nameRow}>
        <strong style={S.name} title={title}>{title || '未命名形象'}</strong>
        <span className="chip chip-c3">我的形象</span>
      </div>
      <div style={S.info}>
        <span style={S.infoLabel}>来源</span><span>飞影 · 我的数字人</span>
        <span style={S.infoLabel}>画幅</span><span>生成后确认</span>
        <span style={S.infoLabel}>封面</span><span>{coverUrl ? '已记录' : '首次生成后自动记录'}</span>
      </div>
      <p style={{ marginTop: 12, fontSize: 11, lineHeight: 1.6, color: 'var(--ink-3)' }}>
        {coverUrl ? '封面是这个形象第一次成功生成时的画面。' : '飞影只给形象名字，没有封面和画幅；生成成功后会自动记住。'}
      </p>
    </div>
  )
}

/** 文本驱动 / 音频驱动：和首页「创作/成片工程」同一套 pill tab。 */
export function DriverTabs({ value, onChange }: {
  value: DriverKind
  onChange: (value: DriverKind) => void
}) {
  return (
    <div className="dh-tabs dh-driver-tabs">
      <button type="button" className={value === 'text' ? 'on' : ''}
              onClick={() => onChange('text')}>
        文本驱动
      </button>
      <button type="button" className={value === 'audio' ? 'on' : ''}
              onClick={() => onChange('audio')}>
        音频驱动
      </button>
    </div>
  )
}

export function VoiceSourcePick({ value, onChange }: {
  value: 'fish' | 'hifly'
  onChange: (value: 'fish' | 'hifly') => void
}) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
      <span style={S.label}>音色来源</span>
      <button type="button" style={value === 'hifly' ? S.optionOn : S.option}
              onClick={() => onChange('hifly')}>
        飞影克隆音
      </button>
      <button type="button" style={value === 'fish' ? S.optionOn : S.option}
              onClick={() => onChange('fish')}>
        Fish 克隆音
      </button>
      <span style={{ fontSize: 10.5, color: 'var(--ink-4)' }}>Fish 需要代理</span>
    </div>
  )
}

export function ScriptBox({ text, disabled, chars, estSec, overLimit, onChange }: {
  text: string
  disabled: boolean
  chars: number
  estSec: number
  overLimit: boolean
  onChange: (text: string) => void
}) {
  return (
    <div className="field">
      <label>文案（数字人照着念）</label>
      <textarea className="input" style={S.textarea} value={text} disabled={disabled}
                placeholder="把要念的稿子贴进来，标点保留，飞影按标点换气。"
                onChange={(event) => onChange(event.target.value)} />
      <div style={S.counter}>
        <span style={overLimit ? S.danger : undefined}>
          {chars} 字 · 约 {estSec} 秒{overLimit ? '（超过 2 分钟，删减或拆成两条）' : ''}
        </span>
        <span>上限约 2 分钟 · 约 {MAX_CHARS} 字</span>
      </div>
    </div>
  )
}

export function GenerateRow({ reason, busy, onGenerate }: {
  reason: string
  busy: AudioBusy
  onGenerate: () => void
}) {
  const blocked = reason !== ''
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
      <button type="button" className="btn btn-primary btn-lg" disabled={blocked || busy !== null}
              title={blocked ? reason : ''} onClick={onGenerate}>
        <Icon name="volume" size={17} />{busy === 'audio' ? '生成中…' : '生成音频'}
      </button>
      <span style={{ fontSize: 11.5, color: blocked ? 'var(--amber)' : 'var(--ink-3)' }}>
        {reason || '先生成音频，试听确认后再提交飞影（会更省钱）。'}
      </span>
    </div>
  )
}

export function SubmittedNote({ task, onAgain }: { task: DigitalHumanTask; onAgain: () => void }) {
  const queued = task.status === 'queued'
  return (
    <div style={S.submitted}>
      <span style={S.submitIc}><Icon name="check" size={18} /></span>
      <div style={{ minWidth: 0 }}>
        <strong style={{ fontSize: 13.5 }}>
          {queued ? '已提交，正在排队' : '已提交，回首页看进度'}
        </strong>
        <p style={{ marginTop: 4, fontSize: 12, lineHeight: 1.6, color: 'var(--ink-2)' }}>
          {queued
            ? `「${task.title}」前面还有任务在生成，完成后会自动提交；最多排队 10 条。`
            : `「${task.title}」正在飞影合成，一般 1–3 分钟；关掉网页也不影响。`}
        </p>
      </div>
      <div style={{ display: 'flex', gap: 8, marginLeft: 'auto', flex: 'none' }}>
        <button type="button" className="btn btn-sm btn-ghost" onClick={onAgain}>再建一条</button>
        <a className="btn btn-sm btn-primary" href="#/digital-human">回首页看进度</a>
      </div>
    </div>
  )
}
