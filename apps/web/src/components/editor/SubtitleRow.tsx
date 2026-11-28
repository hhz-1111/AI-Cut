import type { KeyboardEvent } from 'react'
import type { SubtitleLine } from '../../api/types'
import { formatTimecode, framesToSec } from '../../lib/format'
import { MIN_LINE_FRAMES } from './subtitleModel'
import { Icon } from '../ui/Icon'

export interface SubtitleRowProps {
  line: SubtitleLine
  fps: number
  disabled: boolean
  active: boolean
  /** 被点中（字幕动画绑到这一条），和"播放头正好在这"不是一回事。 */
  selected: boolean
  /** 这条字幕不在任何空镜区间里：列表里单独标出来，别让用户以为它会烧到画面上。 */
  outsideBroll?: boolean
  /** 这条字幕绑的动画名（没有就不显示徽标） */
  animationLabel?: string
  onSeek: () => void
  onTextChange: (lineId: string, text: string) => void
  onNudge: (lineId: string, deltaSec: number) => void
  onDelete: () => void
  /** Enter 在光标处拆成两条；ratio = 光标位置 / 文本长度。 */
  onSplitAtCursor: (lineId: string, ratio: number) => void
  /** Backspace 在文案开头把上一条并进来。 */
  onMergePrev: (lineId: string) => void
}

function stopAnd(event: { stopPropagation: () => void }, action: () => void) {
  event.stopPropagation()
  action()
}

/** 相邻两行按 DOM 顺序取输入框：拆完焦点交给新行，合并后交给上一行。 */
function siblingInput(row: Element | null, direction: 'prev' | 'next'): HTMLTextAreaElement | null {
  const sibling = direction === 'prev' ? row?.previousElementSibling : row?.nextElementSibling
  if (!(sibling instanceof HTMLElement) || !sibling.classList.contains('ed-sub-row')) return null
  return sibling.querySelector<HTMLTextAreaElement>('textarea')
}

export function SubtitleRow(props: SubtitleRowProps) {
  const { line, fps, disabled, active, selected } = props
  const startSec = framesToSec(line.start_frame, fps)
  const durationSec = framesToSec(line.end_frame - line.start_frame, fps)
  const splitAtCaret = (
    event: KeyboardEvent<HTMLTextAreaElement>,
    input: HTMLTextAreaElement,
    row: Element | null,
    caret: number,
    selectionEnd: number,
  ) => {
    const ratio = input.value.length > 0 ? caret / input.value.length : 0
    const splittable = caret === selectionEnd
      && ratio > 0 && ratio < 1
      && line.end_frame - line.start_frame >= MIN_LINE_FRAMES * 2
    if (!splittable) return
    event.preventDefault()
    props.onSplitAtCursor(line.id, ratio)
    window.setTimeout(() => {
      const nextInput = siblingInput(row, 'next')
      nextInput?.focus()
      nextInput?.setSelectionRange(0, 0)
    }, 0)
  }
  const mergePrevRow = (event: KeyboardEvent<HTMLTextAreaElement>, row: Element | null) => {
    const previousInput = siblingInput(row, 'prev')
    if (!previousInput) return
    event.preventDefault()
    props.onMergePrev(line.id)
    window.setTimeout(() => {
      // 合并后接缝就在上一条文字末尾，合并成功时总长减去当前文字长度即接缝
      const seam = Math.max(previousInput.value.length - line.text.length, 0)
      previousInput.focus()
      previousInput.setSelectionRange(seam, seam)
    }, 0)
  }
  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    const input = event.currentTarget
    const row = input.closest('.ed-sub-row')
    // 输入法回车是选字，不是拆分；Ctrl/⌘ 组合键留给全局撤销等快捷键
    if (disabled || event.nativeEvent.isComposing) return
    if (event.ctrlKey || event.metaKey || event.altKey) return
    const caret = input.selectionStart ?? 0
    const selectionEnd = input.selectionEnd ?? 0
    if (event.key === 'Enter' && !event.shiftKey) {
      splitAtCaret(event, input, row, caret, selectionEnd)
      return
    }
    if (event.key === 'Backspace' && caret === 0 && selectionEnd === 0) {
      mergePrevRow(event, row)
    }
  }
  const rowClass = ['ed-sub-row', active ? 'active' : '', selected ? 'selected' : '']
    .filter(Boolean).join(' ')
  return (
    <div
      className={rowClass}
      onClick={props.onSeek}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          props.onSeek()
        }
      }}
    >
      <div className="ed-sub-time">
        <b>{formatTimecode(startSec)}</b>
        <span>{durationSec.toFixed(1)}s</span>
        {props.animationLabel ? (
          <span className="ed-sub-anim-badge" title={`字幕动画：${props.animationLabel}`}>
            ✦ {props.animationLabel}
          </span>
        ) : null}
        {props.outsideBroll ? (
          <span className="ed-sub-anim-badge"
            title="这条字幕不在任何空镜区间里，不会烧在空镜画面上；拖动/改字照样会保存">
            不在空镜区间
          </span>
        ) : null}
      </div>
      <div className="ed-sub-text">
        <textarea
          rows={Math.min(4, Math.max(1, line.text.split('\n').length))}
          value={line.text}
          disabled={disabled}
          aria-label={`字幕 ${line.id}`}
          onClick={(event) => event.stopPropagation()}
          onChange={(event) => props.onTextChange(line.id, event.target.value)}
          onKeyDown={handleKeyDown}
        />
        <div className="ed-sub-actions">
          <div className="ed-nudge">
            <button
              type="button"
              disabled={disabled}
              onClick={(event) => stopAnd(event, () => props.onNudge(line.id, -0.1))}
            >
              − 0.1s
            </button>
            <button
              type="button"
              disabled={disabled}
              onClick={(event) => stopAnd(event, () => props.onNudge(line.id, 0.1))}
            >
              + 0.1s
            </button>
          </div>
          <div className="ed-sub-ops">
            <button
              type="button"
              className="ed-op danger"
              disabled={disabled}
              title="删除这条字幕（保存后生效）"
              onClick={(event) => stopAnd(event, props.onDelete)}
            >
              <Icon name="trash" size={11} />
              删除
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
