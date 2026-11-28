/** 设置页里的一个 key 分组：状态 + 输入 + 保存/清掉；次要 provider 可折叠。 */

import type { KeyStatus } from '../api/clientSettings'
import { statusTextOf, statusTone } from './ui/settingsStatus'

function StatusLine({ status }: { status: KeyStatus }) {
  return (
    <span className="set-status">
      <span className={`set-status-dot${statusTone(status)}`} />
      {statusTextOf(status)}
    </span>
  )
}

export interface SettingsKeySectionProps {
  title: string
  status: KeyStatus
  value: string
  busy: boolean
  placeholder: string
  /** 多把 key：用多行输入（每行一个，后端按逗号/换行拆开）。 */
  multiline?: boolean
  /** 次要区域：默认收起，点标题展开（键盘可操作）。 */
  collapsible?: boolean
  open?: boolean
  onToggle?: () => void
  onValueChange: (value: string) => void
  onSave: () => void
  onClear: () => void
}

export function SettingsKeySection(props: SettingsKeySectionProps) {
  const { status, busy, value } = props
  const inputRow = (
    <div className="set-row set-key-row">
      {props.multiline ? (
        <textarea
          className="input set-key-textarea"
          rows={3}
          autoComplete="off"
          spellCheck={false}
          placeholder={props.placeholder}
          value={value}
          disabled={busy}
          onChange={(event) => props.onValueChange(event.target.value)}
        />
      ) : (
        <input
          className="input"
          type="password"
          autoComplete="off"
          placeholder={props.placeholder}
          value={value}
          disabled={busy}
          onChange={(event) => props.onValueChange(event.target.value)}
        />
      )}
      {status.configured && !status.from_env && (
        <button type="button" className="btn btn-ghost btn-sm"
                disabled={busy} onClick={props.onClear}>
          清掉
        </button>
      )}
      <button type="button" className="btn btn-primary btn-sm"
              disabled={busy || !value.trim()} onClick={props.onSave}>
        {busy ? '保存中…' : '保存'}
      </button>
    </div>
  )
  if (!props.collapsible) {
    return (
      <section className="set-section">
        <div className="set-section-head">
          <strong>{props.title}</strong>
          <StatusLine status={status} />
        </div>
        {inputRow}
      </section>
    )
  }
  return (
    <section className="set-section">
      <button type="button" className="set-collapse" aria-expanded={Boolean(props.open)}
              onClick={props.onToggle}>
        <strong>{props.title}</strong>
        <StatusLine status={status} />
        <span className="set-collapse-state">{props.open ? '收起' : '展开'}</span>
      </button>
      {props.open && inputRow}
    </section>
  )
}
