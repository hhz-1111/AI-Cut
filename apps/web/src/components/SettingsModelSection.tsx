/** 设置页的「模型服务」：下拉选当前服务商，保存后立刻生效。 */

import type { LlmProviderId, LlmSettings } from '../api/clientSettings'
import { statusTextOf, statusTone } from './ui/settingsStatus'

export interface SettingsModelSectionProps {
  settings: LlmSettings
  draft: LlmProviderId
  busy: boolean
  onDraftChange: (provider: LlmProviderId) => void
  onSave: () => void
}

export function SettingsModelSection(props: SettingsModelSectionProps) {
  const { settings, draft, busy } = props
  const active = settings.providers.find((item) => item.id === settings.active)
  return (
    <section className="set-section">
      <div className="set-section-head"><strong>模型服务</strong></div>
      <div className="set-row">
        <select
          className="set-select"
          aria-label="模型服务"
          value={draft}
          disabled={busy}
          onChange={(event) => props.onDraftChange(event.target.value as LlmProviderId)}
        >
          {settings.providers.map((item) => (
            <option key={item.id} value={item.id}>{item.label}</option>
          ))}
        </select>
        <button type="button" className="btn btn-primary btn-sm"
                disabled={busy || draft === settings.active} onClick={props.onSave}>
          {busy ? '保存中…' : '保存'}
        </button>
      </div>
      {active && (
        <p className="set-status set-status-current">
          <span className={`set-status-dot${statusTone(active)}`} />
          当前：{active.label} · {statusTextOf(active)}
        </p>
      )}
    </section>
  )
}
