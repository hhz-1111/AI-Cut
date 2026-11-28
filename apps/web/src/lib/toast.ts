/** 全局提示条。模块级订阅，不引状态库；ToastHost 负责画出来。 */

export type ToastKind = 'ok' | 'error' | 'info'

export interface ToastItem {
  id: number
  kind: ToastKind
  text: string
}

type ToastListener = (items: ToastItem[]) => void

const listeners = new Set<ToastListener>()
const DURATION_MS = 3500

let items: ToastItem[] = []
let nextId = 1

function notify(): void {
  for (const listener of listeners) listener(items)
}

export function subscribeToasts(listener: ToastListener): () => void {
  listeners.add(listener)
  listener(items)
  return () => listeners.delete(listener)
}

export function toast(kind: ToastKind, text: string): void {
  const item: ToastItem = { id: nextId, kind, text }
  nextId += 1
  items = [...items, item]
  notify()
  window.setTimeout(() => dismissToast(item.id), DURATION_MS)
}

export function dismissToast(id: number): void {
  const next = items.filter((item) => item.id !== id)
  if (next.length === items.length) return
  items = next
  notify()
}
