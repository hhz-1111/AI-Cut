/**
 * 尾触发防抖：返回取消函数。
 *
 * 给 effect 用：`return debounce(fn, ms)` 就能在依赖变化时取消上一次；
 * 行为就是 setTimeout 延迟执行一次，和原来各处手写的一样。
 */
export function debounce(fn: () => void, ms: number): () => void {
  const timer = window.setTimeout(fn, ms)
  return () => window.clearTimeout(timer)
}
