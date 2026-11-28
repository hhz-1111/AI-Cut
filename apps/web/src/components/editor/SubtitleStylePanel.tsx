/** 字幕样式面板：字体、字号/描边/阴影、位置/字宽/字距、颜色与底框。改动即时进本地草稿。 */

import { useEffect, useState } from 'react'
import { listFonts } from '../../api/client'
import type { FontOption, SubtitleLine, SubtitleStyleSpec } from '../../api/types'
import { FALLBACK_FONTS } from '../../lib/subtitleStyle'
import { SUBTITLE_PRESETS } from '../../lib/subtitlePresets'
import { effectiveStyle } from './subtitleEffectiveStyle'
import { ensureFontLoaded } from '../../lib/fontLoader'
import { toast } from '../../lib/toast'
import { SubtitleTextEditor } from './SubtitleTextEditor'
import type { SubtitlePreset } from '../../lib/subtitlePresets'
import type { TextRange } from './SubtitleTextEditor'
import '../../styles/subtitleStyle.css'

export interface SubtitleStylePanelProps {
  style: SubtitleStyleSpec
  line: SubtitleLine | null
  /** 时间轴框选的其它字幕行（不含代表行也可以）：行级样式参数会一起写到这些行。 */
  multiLineIds?: string[]
  busy: boolean
  /** 文本框里选中的字；有值时颜色/描边只改这几个字。 */
  selection: TextRange | null
  onSelectionChange: (range: TextRange | null) => void
  /** 写全局样式：只有勾了「应用到所有」才会调（草稿层同时清各行手调标记）。 */
  onChange: (patch: Partial<SubtitleStyleSpec>) => void
  onTextChange: (lineId: string, text: string) => void
  /** 只改这一行的样式（写进 style_override）。 */
  onLineStyleChange: (lineId: string, patch: Record<string, unknown>) => void
  /** 只改选中几个字的颜色/描边。 */
  onRangeStyle: (range: TextRange, patch: Record<string, unknown>) => void
  onPreset: (preset: SubtitlePreset, range: TextRange | null) => void
  onClearRange: (range: TextRange | null) => void
  onReset: () => void
}

function useFonts(): { fonts: FontOption[]; error: string } {
  const [fonts, setFonts] = useState<FontOption[]>(FALLBACK_FONTS)
  const [error, setError] = useState('')
  useEffect(() => {
    let alive = true
    listFonts()
      .then((list) => {
        if (alive && list.length > 0) setFonts(list)
      })
      .catch(() => {
        if (alive) setError('字体列表没加载出来，先用默认「特黑体」')
      })
    return () => {
      alive = false
    }
  }, [])
  return { fonts, error }
}

interface SliderProps {
  label: string
  value: number
  min: number
  max: number
  step: number
  busy: boolean
  disabled?: boolean
  format: (value: number) => string
  onChange: (value: number) => void
}

function StyleSlider({ label, value, min, max, step, busy, disabled, format, onChange }: SliderProps) {
  return (
    <label className="ed-style-slider">
      <span className="ed-style-label">{label}</span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={busy || disabled}
        onChange={(event) => onChange(Number(event.target.value))}
      />
      <span className="ed-style-value">{format(value)}</span>
    </label>
  )
}

function percentOf(value: number, digits = 1): string {
  return `${(value * 100).toFixed(digits)}%`
}

function FontGroup(props: {
  style: SubtitleStyleSpec
  fonts: FontOption[]
  error: string
  busy: boolean
  disabled: boolean
  onChange: (patch: Partial<SubtitleStyleSpec>) => void
}) {
  const { style, fonts, error, busy, disabled, onChange } = props
  const off = busy || disabled
  const options = fonts.some((item) => item.label === style.font)
    ? fonts
    : [{ label: style.font, internal: style.font }, ...fonts]
  return (
    <div className={`ed-style-group${disabled ? ' is-disabled' : ''}`}>
      <h5>字体</h5>
      <div className="ed-style-row">
        <select
          className="ed-style-select"
          value={style.font}
          disabled={off}
          onChange={(event) => onChange({ font: event.target.value })}
        >
          {options.map((item) => (
            <option key={item.label} value={item.label}>
              {item.label}
              {item.note ? `（${item.note}）` : ''}
            </option>
          ))}
        </select>
        <button type="button" className={style.bold ? 'ed-switch on' : 'ed-switch'}
          role="switch" aria-checked={style.bold} aria-label="粗体" disabled={off}
          onClick={() => onChange({ bold: !style.bold })} />
      </div>
      {error && <p className="ed-style-hint">{error}</p>}
    </div>
  )
}

function MetricsGroup(props: {
  style: SubtitleStyleSpec
  busy: boolean
  /** 没选中行（控件全禁用）。 */
  disabled: boolean
  /** 花字行描边/阴影由花字样式决定，不能调。 */
  outlineDisabled: boolean
  /** 有选中行时描边粗细只改这一行；没有就改整片。 */
  outlineValue: number
  onChange: (patch: Partial<SubtitleStyleSpec>) => void
  onOutlineChange: (patch: Partial<SubtitleStyleSpec>) => void
}) {
  const { style, busy, onChange, onOutlineChange } = props
  return (
    <div className={`ed-style-group${props.disabled ? ' is-disabled' : ''}`}>
      <h5>字号与描边</h5>
      <StyleSlider label="字号" value={style.size_pct} min={1} max={8} step={0.05} busy={busy}
        disabled={props.disabled}
        format={(value) => `${value.toFixed(1)}%`} onChange={(size_pct) => onChange({ size_pct })} />
      <StyleSlider label="描边" value={props.outlineValue} min={0} max={2} step={0.05} busy={busy}
        disabled={props.disabled || props.outlineDisabled}
        format={(value) => `${value.toFixed(2)}%`} onChange={(outline_pct) => onOutlineChange({ outline_pct })} />
      <StyleSlider label="阴影" value={style.shadow_pct} min={0} max={2} step={0.05} busy={busy}
        disabled={props.disabled || props.outlineDisabled}
        format={(value) => `${value.toFixed(2)}%`} onChange={(shadow_pct) => onChange({ shadow_pct })} />
    </div>
  )
}

function LayoutGroup(props: {
  style: SubtitleStyleSpec
  busy: boolean
  disabled: boolean
  onChange: (patch: Partial<SubtitleStyleSpec>) => void
}) {
  const { style, busy, disabled, onChange } = props
  return (
    <div className={`ed-style-group${disabled ? ' is-disabled' : ''}`}>
      <h5>位置与宽度</h5>
      <div className="ed-style-pair">
        <StyleSlider label="横向" value={style.position_x} min={0.05} max={0.95} step={0.001} busy={busy}
          disabled={disabled}
          format={(value) => percentOf(value)} onChange={(position_x) => onChange({ position_x })} />
        <StyleSlider label="纵向" value={style.position_y} min={0.05} max={0.95} step={0.001} busy={busy}
          disabled={disabled}
          format={(value) => percentOf(value)} onChange={(position_y) => onChange({ position_y })} />
      </div>
      <div className="ed-style-pair">
        <StyleSlider label="行距" value={style.line_spacing_pct} min={-5} max={20} step={0.5} busy={busy}
          disabled={disabled}
          format={(value) => `${value.toFixed(1)}%`} onChange={(line_spacing_pct) => onChange({ line_spacing_pct })} />
        <StyleSlider label="字距" value={style.letter_spacing_pct} min={-5} max={20} step={0.5} busy={busy}
          disabled={disabled}
          format={(value) => `${value.toFixed(1)}%`} onChange={(letter_spacing_pct) => onChange({ letter_spacing_pct })} />
      </div>
    </div>
  )
}

function ColorInput(props: {
  label: string
  value: string
  busy: boolean
  onChange: (value: string) => void
}) {
  return (
    <label className="ed-style-color">
      <span>{props.label}</span>
      <input
        type="color"
        value={props.value}
        disabled={props.busy}
        onChange={(event) => props.onChange(event.target.value)}
      />
    </label>
  )
}

/** 底框控件：开关 + 颜色 + 透明度 + 圆角。圆角和透明度只在开着底框时才有意义。 */
function BoxControls(props: {
  style: SubtitleStyleSpec
  busy: boolean
  onChange: (patch: Partial<SubtitleStyleSpec>) => void
}) {
  const { style, busy, onChange } = props
  return (
    <>
      <div className="ed-style-row">
        <span className="ed-style-label">底框</span>
        <button
          type="button"
          className={style.box_enabled ? 'ed-switch on' : 'ed-switch'}
          role="switch"
          aria-checked={style.box_enabled}
          aria-label="字幕底框"
          disabled={busy}
          onClick={() => onChange({ box_enabled: !style.box_enabled })}
        />
        <ColorInput label="底框色" value={style.box_color} busy={busy}
          onChange={(box_color) => onChange({ box_color })} />
      </div>
      {style.box_enabled && (
        <>
          <StyleSlider label="透明度" value={style.box_alpha} min={0} max={255} step={5} busy={busy}
            format={(value) => `${Math.round((value / 255) * 100)}%`}
            onChange={(box_alpha) => onChange({ box_alpha })} />
          <StyleSlider label="圆角" value={style.box_radius_pct} min={0} max={50} step={1} busy={busy}
            format={(value) => `${Math.round(value)}%`}
            onChange={(box_radius_pct) => onChange({ box_radius_pct })} />
        </>
      )}
    </>
  )
}

function PresetChips(props: {
  busy: boolean
  selection: TextRange | null
  onChange: (patch: Partial<SubtitleStyleSpec>) => void
  onPreset: (preset: SubtitlePreset, range: TextRange | null) => void
  onClearRange: (range: TextRange | null) => void
}) {
  return (
    <div className="ed-preset-grid" aria-label="常用字幕样式">
      {SUBTITLE_PRESETS.map((preset) => (
        <button key={preset.id} type="button" className="ed-preset-card"
          disabled={props.busy} title={preset.name}
          onClick={() => props.selection
            ? props.onPreset(preset, props.selection)
            : props.onChange({ color: preset.color, outline_color: preset.outline_color })}>
          <b style={{ color: preset.color, WebkitTextStroke: `1.2px ${preset.outline_color}` }}>T</b>
        </button>
      ))}
      {props.selection && (
        <button type="button" className="ed-preset-clear" disabled={props.busy}
          onClick={() => props.onClearRange(props.selection)}>
          清
        </button>
      )}
    </div>
  )
}

function ColorGroup(props: {
  style: SubtitleStyleSpec
  busy: boolean
  disabled: boolean
  selection: TextRange | null
  onChange: (patch: Partial<SubtitleStyleSpec>) => void
  onPreset: (preset: SubtitlePreset, range: TextRange | null) => void
  onClearRange: (range: TextRange | null) => void
}) {
  const { style, busy, disabled, onChange } = props
  const off = busy || disabled
  return (
    <div className={`ed-style-group${disabled ? ' is-disabled' : ''}`}>
      <h5>颜色与底框</h5>
      <div className="ed-style-row">
        <ColorInput label="字幕色" value={style.color} busy={off}
          onChange={(color) => onChange({ color })} />
        <ColorInput label="描边色" value={style.outline_color} busy={off}
          onChange={(outline_color) => onChange({ outline_color })} />
      </div>
      <PresetChips busy={off} selection={props.selection} onChange={onChange}
        onPreset={props.onPreset} onClearRange={props.onClearRange} />
      <BoxControls style={style} busy={off} onChange={onChange} />
    </div>
  )
}

/** 「字幕样式」子页的内容区：文本框 + 字体/字号/描边/行距/字距/颜色。 */
export function SubtitleStylePanel(props: SubtitleStylePanelProps) {
  const { style, line, busy, onChange, onTextChange, onPreset, onClearRange, onReset } = props
  const { fonts, error } = useFonts()
  const [scope, setScope] = useState<'line' | 'all'>('line')
  const [, setFontVersion] = useState(0)
  const multiCount = props.multiLineIds?.length ?? 0
  const multiSelected = multiCount > 1
  // 滑块要显示"这一行现在实际用的样式"：行内手调的值存在 style_override 里，
  // 出片/预览就是按它算的；面板只读全局 style 的话，拖完滑杆值会弹回去（看起来拉不动）
  const effective = effectiveStyle(style, line, scope)
  // 花字的颜色/描边/阴影/底框由花字样式本身决定，这些控件灰掉；能调字号/位置/行距/字距。
  // 勾了“应用到所有”就是改全局样式，不受花字限制（否则批量改样式反而做不了）
  const huaziLocked = Boolean(line?.huazi) && scope === 'line'
  useEffect(() => {
    if (!style.font) return
    let alive = true
    ensureFontLoaded(style.font)
      .then(() => {
        if (alive) setFontVersion((value) => value + 1)
      })
      .catch(() => {
        if (alive) toast('error', '字体文件没加载出来，预览用系统字体兜底')
      })
    return () => {
      alive = false
    }
  }, [style.font])
  const outlineOverride = readOutline(line)
  // 没选中行时一律不许写样式：以前这种时候会静默落到全局 onChange，点一下「白字红边」
  // 全片都变了（用户报告的原症状）。宁可禁用，也不猜用户想改哪。
  const noLine = line === null
  /** 行级样式写到哪些行：时间轴多选时 fan-out 到全部选中行，否则只写代表行。 */
  const applyLineStyle = (patch: Partial<SubtitleStyleSpec>) => {
    if (!line) return
    const targets = multiSelected && props.multiLineIds ? props.multiLineIds : [line.id]
    for (const lineId of targets) props.onLineStyleChange(lineId, toOverride(patch))
  }
  const applyStyle = (patch: Partial<SubtitleStyleSpec>) => {
    if (!line) return
    const key = Object.keys(patch)[0] ?? ''
    const rangeable = key === 'color' || key === 'outline_color' || key === 'size_pct'
    if (props.selection && rangeable) {
      props.onRangeStyle(props.selection, patch)
      return
    }
    if (scope === 'line') {
      applyLineStyle(patch)
      return
    }
    // 勾了「应用到所有」：写全局；草稿层（applyStyleToAll）同时清掉各行的 _manual
    onChange(patch)
  }
  const applyOutline = (patch: Partial<SubtitleStyleSpec>) => {
    if (!line) return
    if (scope === 'line') {
      applyLineStyle(patch)
      return
    }
    onChange(patch)
  }
  const applyPreset = (preset: SubtitlePreset, range: TextRange | null) => {
    if (range) { onPreset(preset, range); return }
    applyStyle({ color: preset.color, outline_color: preset.outline_color })
  }
  return (
    <section className="ed-style-panel">
      <div className="ed-style-body">
        {/* 没选行时用提示顶掉文本框：面板本来一屏就紧，别再加一块把下面的控件挤出去 */}
        {multiSelected ? (
          <p className="ed-style-multi">已选 {multiCount} 条字幕，改样式会一起应用</p>
        ) : noLine ? (
          <p className="ed-style-notice">
            先点一条字幕（左边列表或下面时间轴上的字幕块），再改样式。没选中行时下面这些控件是灰的，免得改了全片。
          </p>
        ) : (
          <SubtitleTextEditor
            line={line}
            disabled={busy}
            onTextChange={onTextChange}
            onSelectionChange={props.onSelectionChange}
          />
        )}
        <label className="ed-apply-all">
          <input type="checkbox" checked={scope === 'all'} disabled={noLine || busy}
            onChange={(event) => setScope(event.target.checked ? 'all' : 'line')} />
          <span>将字幕、花字样式应用到所有字幕</span>
        </label>
        {huaziLocked && (
          <p className="ed-style-hint">
            花字行只能调字号、横向/纵向位置、行距、字距；字体、颜色、描边、阴影、底框由花字样式决定。
          </p>
        )}
        <FontGroup style={effective} fonts={fonts} error={error} busy={busy}
          disabled={huaziLocked || noLine} onChange={applyStyle} />
        <MetricsGroup style={effective} busy={busy} disabled={noLine} outlineDisabled={huaziLocked}
          outlineValue={outlineOverride ?? effective.outline_pct}
          onChange={applyStyle} onOutlineChange={applyOutline} />
        <LayoutGroup style={effective} busy={busy} disabled={noLine} onChange={applyStyle} />
        <ColorGroup style={effective} busy={busy} disabled={huaziLocked || noLine}
          selection={props.selection}
          onChange={applyStyle} onPreset={applyPreset} onClearRange={onClearRange} />
        <div className="ed-style-foot">
          <button type="button" className="btn btn-sm" disabled={busy || noLine}
            title="把全片字幕样式恢复默认（会清掉逐行手调）" onClick={onReset}>
            恢复默认
          </button>
        </div>
      </div>
    </section>
  )
}

/** 这一行的 style_override 里有没有单独的描边粗细。 */
function readOutline(line: SubtitleLine | null): number | null {
  const value = line?.style_override?.outline_pct
  return typeof value === 'number' ? value : null
}

/** 样式 patch → style_override 的键（颜色/描边粗细逐行存）。 */
function toOverride(patch: Partial<SubtitleStyleSpec>): Record<string, unknown> {
  return { ...patch }
}
