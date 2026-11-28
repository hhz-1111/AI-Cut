/** 键盘撤销/重做快捷键：只在对应编辑区激活时接管 Ctrl+Z / Ctrl+Y。
 *
 * 独立一层是为了让区间编辑和字幕编辑共用同一套按键规则，不在各自的
 * 状态 hook 里各写一遍；输入框内不拦截，交给浏览器原生撤销。
 */

import { useEffect } from 'react'

export function useHistoryShortcuts(
  enabled: boolean,
  undo: () => void,
  redo: () => void,
): void {
  useEffect(() => {
    if (!enabled) return
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA'
        || target.isContentEditable)) return
      if (!(event.ctrlKey || event.metaKey)) return
      const key = event.key.toLowerCase()
      if (key === 'z' && !event.shiftKey) {
        event.preventDefault()
        undo()
      } else if (key === 'y' || (key === 'z' && event.shiftKey)) {
        event.preventDefault()
        redo()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [enabled, redo, undo])
}
