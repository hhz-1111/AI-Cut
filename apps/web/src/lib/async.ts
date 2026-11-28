/** 等待工具：普通 sleep 和带取消的 wait。 */

export function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}

/** 可被 AbortSignal 取消的等待；取消时 reject DOMException(AbortError)。 */
export function wait(ms: number, signal?: AbortSignal,
                     message = '等待已取消'): Promise<void> {
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      window.clearTimeout(timer)
      reject(new DOMException(message, 'AbortError'))
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}
