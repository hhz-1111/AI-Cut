/** 删段之后「后面 N 条字幕没跟着移动，要一起前移吗？」的提示条 + 剪辑写入中提示。 */

import type { ClipShiftPrompt } from './useClipEdit'

const BAR = {
  display: 'flex',
  alignItems: 'center',
  gap: 10,
  padding: '5px 10px',
  background: 'var(--brand-soft)',
  borderBottom: '1px solid var(--brand-line)',
  color: 'var(--ink)',
  fontSize: 12,
  flex: 'none',
} as const

const BUTTON = {
  border: '1px solid var(--brand-line)',
  background: 'transparent',
  color: 'var(--ink)',
  borderRadius: 6,
  padding: '2px 10px',
  fontSize: 12,
  cursor: 'pointer',
} as const

export interface ClipShiftBarProps {
  prompt: ClipShiftPrompt | null
  saving: boolean
  onShift: () => void
  onDismiss: () => void
}

export function ClipShiftBar({ prompt, saving, onShift, onDismiss }: ClipShiftBarProps) {
  if (saving) {
    return <div style={BAR}>剪辑保存中…</div>
  }
  if (!prompt) return null
  return (
    <div style={BAR}>
      <span>后面 {prompt.notMoved} 条字幕没跟着移动，要一起前移吗？</span>
      <button type="button" style={BUTTON} onClick={onShift}>一起移</button>
      <button type="button" style={BUTTON} onClick={onDismiss}>不用</button>
    </div>
  )
}
