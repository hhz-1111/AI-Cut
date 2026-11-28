/** 画面角标：角标开关（默认开）+ LOGO 三选一 + 警示语二选一（腾讯 / 字节，必选）。 */

import type { ExportOverlayMeta, ExportWarning } from '../../api/types'
import { Icon } from '../ui/Icon'
import { isWarning, markThumbStyle, overlayPreviewUrl } from './exportModel'

const WARNING_NOTE: Record<ExportWarning, string> = {
  tencent: '右下角 · 三行',
  bytedance: '下方 · 单行',
}

function MarkThumb({ meta }: { meta: ExportOverlayMeta | null | undefined }) {
  return (
    <span className="exp-thumb">
      {meta ? <img src={overlayPreviewUrl(meta)} alt="" style={markThumbStyle(meta)} loading="lazy" /> : null}
    </span>
  )
}

function LogoToggle(props: { on: boolean; onToggle: () => void }) {
  return (
    <div className="exp-switch-row">
      <span className="exp-switch-text">角标开关</span>
      <button
        type="button"
        className={props.on ? 'exp-switch on' : 'exp-switch'}
        role="switch"
        aria-checked={props.on}
        aria-label="角标开关"
        onClick={props.onToggle}
      />
    </div>
  )
}

function LogoOptionCard(props: {
  meta: ExportOverlayMeta
  active: boolean
  disabled: boolean
  onPick: () => void
}) {
  return (
    <button
      type="button"
      className={props.active ? 'exp-mark exp-mark-half on' : 'exp-mark exp-mark-half'}
      aria-pressed={props.active}
      disabled={props.disabled}
      onClick={props.onPick}
    >
      <MarkThumb meta={props.meta} />
      <span className="exp-mark-text">
        <strong>{props.meta.label}</strong>
        <small>{props.meta.key === 'logo' ? '左上角 · LOGO' : '左下角 · 横幅'}</small>
      </span>
      <span className={props.active ? 'exp-radio on' : 'exp-radio'} aria-hidden="true">
        {props.active && <Icon name="check" size={11} />}
      </span>
    </button>
  )
}

function WarningCard(props: {
  meta: ExportOverlayMeta
  active: boolean
  onPick: () => void
}) {
  const key = isWarning(props.meta.key) ? props.meta.key : null
  return (
    <button
      type="button"
      className={props.active ? 'exp-mark exp-mark-half on' : 'exp-mark exp-mark-half'}
      aria-pressed={props.active}
      onClick={props.onPick}
    >
      <MarkThumb meta={props.meta} />
      <span className="exp-mark-text">
        <strong>{props.meta.label}</strong>
        <small>{key ? WARNING_NOTE[key] : '固定位置'}</small>
      </span>
      <span className={props.active ? 'exp-radio on' : 'exp-radio'} aria-hidden="true">
        {props.active && <Icon name="check" size={11} />}
      </span>
    </button>
  )
}

export interface ExportOverlayPickerProps {
  /** 角标开关：关掉后导出/预览/自动出片都不叠左上角角标。 */
  logo: boolean
  logoKey: string
  logos: ExportOverlayMeta[]
  warnings: ExportOverlayMeta[]
  warning: ExportWarning | ''
  onLogo: (on: boolean) => void
  onLogoKey: (key: string) => void
  onWarning: (key: ExportWarning) => void
}

export function ExportOverlayPicker(props: ExportOverlayPickerProps) {
  return (
    <div className="exp-marks">
      <LogoToggle on={props.logo} onToggle={() => props.onLogo(!props.logo)} />
      <div className="exp-mark-grid exp-logo-grid">
        {props.logos.map((meta) => (
          <LogoOptionCard
            key={meta.key}
            meta={meta}
            active={props.logoKey === meta.key}
            disabled={!props.logo}
            onPick={() => props.onLogoKey(meta.key)}
          />
        ))}
      </div>
      {props.warnings.length > 0 ? (
        <div className="exp-mark-grid">
          {props.warnings.map((meta) => (
            <WarningCard
              key={meta.key}
              meta={meta}
              active={props.warning === meta.key}
              onPick={() => {
                if (isWarning(meta.key)) props.onWarning(meta.key)
              }}
            />
          ))}
        </div>
      ) : (
        <p className="exp-note-line">
          <Icon name="warning" size={13} />
          后端没配警示语图（config 里的 overlays），暂时导不出带角标的成片。
        </p>
      )}
    </div>
  )
}
