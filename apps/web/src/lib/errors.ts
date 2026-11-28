import { ApiError } from '../api/client'

/** 报错统一翻译成人话。ApiError 的消息是后端给的人话，原样用。 */
export function describeError(exc: unknown): string {
  if (exc instanceof ApiError) return exc.message
  if (exc instanceof Error) return `连不上后端：${exc.message}`
  return `连不上后端：${String(exc)}`
}
