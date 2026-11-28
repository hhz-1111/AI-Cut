/** 统一的 Esc 监听：只统一监听，关闭动作/是否启用由调用方决定。 */

import { useEffect, useRef } from 'react'

export interface EscapeOptions {
  /** true = 焦点在输入框/文本域/下拉里时不响应（保留旧的"编辑中让路"行为）。 */
  ignoreEditable?: boolean
}

function inEditable(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  if (!element) return false
  return element.tagName === 'INPUT' || element.tagName === 'TEXTAREA'
    || element.isContentEditable || element.tagName === 'SELECT'
}

export function useEscapeKey(enabled: boolean, onEscape: () => void,
                             options: EscapeOptions = {}): void {
  const callbackRef = useRef(onEscape)
  callbackRef.current = onEscape
  const ignoreEditable = Boolean(options.ignoreEditable)
  useEffect(() => {
    if (!enabled) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (ignoreEditable && inEditable(event.target)) return
      callbackRef.current()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [enabled, ignoreEditable])
}
