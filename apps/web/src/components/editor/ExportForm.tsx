/** 导出表单态：文件名 + 保存位置 + 画面角标 + 预检结果。纯展示，状态在 useExportRunner。 */

import type { ReactNode } from 'react'
import { Icon } from '../ui/Icon'
import { Spinner } from '../ui/Spinner'
import type { ExportOptions } from '../../api/types'
import { ExportFolderField } from './ExportFolderField'
import { ExportOverlayPicker } from './ExportOverlayPicker'
import {
  WARNING_LABELS,
  filenameError,
  folderError,
  isWarning,
  withMp4,
  type CanvasChoice,
  type ExportDraft,
  type FpsChoice,
} from './exportModel'

export interface ExportFormProps {
  options: ExportOptions | null
  optionsError: string
  draft: ExportDraft
  /** 导出尺寸选项：源片尺寸 + 同方向的 1080/720。 */
  canvasChoices: CanvasChoice[]
  /** 成片帧率选项：工程帧率（默认）+ 25/30/60。 */
  fpsChoices: FpsChoice[]
  problems: string[]
  notes: string[]
  checking: boolean
  checked: boolean
  error: string
  updateDraft: (patch: Partial<ExportDraft>) => void
  reloadOptions: () => void
}

function Section(props: { label: string; aside?: string; children: ReactNode }) {
  return (
    <section className="exp-section">
      <div className="exp-field-head">
        <span className="exp-label">{props.label}</span>
        {props.aside && <span className="exp-field-aside">{props.aside}</span>}
      </div>
      {props.children}
    </section>
  )
}

function FilenameInput(props: {
  value: string
  onChange: (value: string) => void
}) {
  const error = filenameError(props.value)
  return (
    <div className="exp-field">
      <div className={error ? 'exp-name exp-name-error' : 'exp-name'}>
        <Icon name="film" size={15} />
        <input
          value={props.value}
          spellCheck={false}
          placeholder="比如：普拉提_成片"
          aria-label="成片文件名"
          onChange={(event) => props.onChange(event.target.value)}
        />
        <span className="exp-ext">.mp4</span>
      </div>
      {error ? (
        <p className="exp-error">{error}</p>
      ) : (
        <p className="exp-hint">
          最终文件叫 <b>{withMp4(props.value)}</b>；非法字符（\ / : * ? &quot; &lt; &gt; |）自动换成下划线。
        </p>
      )}
    </div>
  )
}

/**
 * 预检结果区：**状态行永远在，高度固定**；检查中只是把文字换成"正在检查…"，
 * 不把整块结果换掉 —— 否则每切一次警示语，弹窗就长高/缩回一次（就是那个"闪"）。
 * 旧的 problems 在检查期间继续显示，等新结果回来再整体替换。
 */
function CheckArea(props: { problems: string[]; notes: string[]; checking: boolean; checked: boolean }) {
  const line = props.checking
    ? <><span className="spinner spinner-sm" />正在检查字幕和角标…</>
    : props.problems.length > 0
      ? <><Icon name="warning" size={13} />先处理这些问题才能导出</>
      : props.checked
        ? <><Icon name="check" size={13} />字幕和角标不冲突</>
        : <span>切换选项后会自动检查字幕会不会压住角标</span>
  return (
    <div className={props.problems.length > 0 ? 'exp-check exp-check-warn' : 'exp-check'}>
      <p className={props.checking ? 'exp-check-line busy' : 'exp-check-line'}>{line}</p>
      {props.problems.length > 0 && (
        <div className="exp-problems">
          {props.problems.map((problem) => (
            <p className="exp-problem" key={problem}>
              {problem}
            </p>
          ))}
        </div>
      )}
      {props.notes.length > 0 && (
        <div className="exp-notes">
          {props.notes.map((note) => (
            <p key={note}>
              <Icon name="info" size={13} />
              {note}
            </p>
          ))}
        </div>
      )}
    </div>
  )
}

function OptionsError(props: { message: string; onRetry: () => void }) {
  return (
    <div className="exp-options-error">
      <div className="exp-problem-head">
        <Icon name="warning" size={15} />
        读不到导出默认设置
      </div>
      <p>{props.message}</p>
      <button type="button" className="btn btn-sm" onClick={props.onRetry}>
        <Icon name="refresh" size={13} />
        重试
      </button>
    </div>
  )
}

export function ExportForm(props: ExportFormProps) {
  const { options, draft, updateDraft } = props
  if (props.optionsError) {
    return <OptionsError message={props.optionsError} onRetry={props.reloadOptions} />
  }
  if (!options) {
    return (
      <div className="exp-loading">
        <Spinner label="正在读取导出默认设置…" />
      </div>
    )
  }
  const dirError = draft.folder && folderError(draft.folder) ? folderError(draft.folder) : ''
  return (
    <div className="exp-form">
      <ExportFolderField
        value={draft.folder}
        defaultFolder={options.default_folder}
        lastFolder={options.last?.folder ?? ''}
        error={dirError}
        onChange={(folder) => updateDraft({ folder })}
      />

      <Section label="文件名">
        <FilenameInput value={draft.filename} onChange={(filename) => updateDraft({ filename })} />
      </Section>

      <Section label="导出尺寸" aside="默认和源片一样；只有要改交付尺寸时才切">
        <div className="exp-field">
          <select
            className="exp-canvas-select"
            aria-label="导出尺寸"
            value={draft.canvas ? `${draft.canvas.w}x${draft.canvas.h}` : 'source'}
            onChange={(event) => {
              const value = event.target.value
              const choice = props.canvasChoices.find((item) =>
                (item.canvas ? `${item.canvas.w}x${item.canvas.h}` : 'source') === value)
              updateDraft({ canvas: choice?.canvas ?? null })
            }}
          >
            {props.canvasChoices.map((choice) => (
              <option
                key={choice.key}
                value={choice.canvas ? `${choice.canvas.w}x${choice.canvas.h}` : 'source'}
              >
                {choice.label}
              </option>
            ))}
          </select>
          <p className="exp-hint">
            选“源片尺寸”时，出片宽高跟原片一致；选 1080/720 会缩放画面，字幕/角标一起按新画布排。
          </p>
        </div>
      </Section>

      <Section label="导出帧率" aside="默认和工程一样；只改成片帧率，时长不变">
        <div className="exp-field">
          <select
            className="exp-canvas-select"
            aria-label="导出帧率"
            value={draft.fps}
            onChange={(event) => updateDraft({ fps: event.target.value })}
          >
            {props.fpsChoices.map((choice) => (
              <option key={choice.key} value={choice.fps}>
                {choice.label}
              </option>
            ))}
          </select>
          <p className="exp-hint">
            时间轴、字幕、特效不重算，出片时长和工程一样。
          </p>
        </div>
      </Section>

      <Section label="画面角标">
        <ExportOverlayPicker
          logo={draft.logo}
          logoKey={draft.logo_key}
          logos={options.logo_options?.length ? options.logo_options : [options.logo]}
          warnings={options.warnings}
          warning={draft.warning}
          onLogo={(logo) => updateDraft({ logo })}
          onLogoKey={(logo_key) => updateDraft({ logo_key })}
          onWarning={(warning) => updateDraft({ warning })}
        />
        {!isWarning(draft.warning) && (
          <p className="exp-error">警示语必须选一个（{WARNING_LABELS.tencent} 或 {WARNING_LABELS.bytedance}）</p>
        )}
        <CheckArea
          problems={props.problems}
          notes={props.notes}
          checking={props.checking}
          checked={props.checked}
        />
      </Section>

      {props.error && (
        <div className="exp-error-strip">
          <Icon name="warning" size={15} />
          <span>{props.error}</span>
        </div>
      )}
    </div>
  )
}
