/**
 * 方向键连续微调的"提交合并"：一个 200ms 窗口只提交一次。
 *
 * 为什么需要：`nudgeInterval` 每次按键都会写整份时间轴（实测 23.5KB/次），
 * 长按方向键时系统自动重复 ~30 次/秒 → 2 秒写 1.38MB。合并后同一窗口只写一份。
 *
 * 行为变化（有意）：连续微调的**撤销粒度**从"每次按键"变成"一个窗口"——
 * 窗口内只在第一下压一次撤销栈，undo 一步回到连续微调之前。
 * keyup / 切页 / 切行时调用 `flush()` 立刻提交，不丢最后一次。
 */

/** 合并窗口：够短（长按 2 秒也只写 ~10 次），够长（一次连按不会拆成多次写盘）。 */
export const NUDGE_BATCH_MS = 200

export interface NudgeBatch {
  /** 新窗口的第一下返回 true（调用方据此只压一次撤销栈）。 */
  begin: () => boolean
  pending: () => boolean
  /** 用新的提交动作重置窗口计时。 */
  schedule: (run: () => void) => void
  /** 立刻执行待提交动作（keyup / 切页 / 切行 / 卸载前）。 */
  flush: () => void
  /** 丢掉待提交动作（真卸载、且已自行 flush 过时兜底）。 */
  dispose: () => void
}

export function createNudgeBatch(delayMs: number = NUDGE_BATCH_MS): NudgeBatch {
  let timer: ReturnType<typeof setTimeout> | null = null
  let task: (() => void) | null = null
  let active = false

  const clear = () => {
    if (timer !== null) clearTimeout(timer)
    timer = null
  }
  const fire = () => {
    const run = task
    task = null
    active = false
    clear()
    run?.()
  }

  return {
    begin: () => {
      const fresh = !active
      active = true
      return fresh
    },
    pending: () => active,
    schedule: (run) => {
      clear()
      task = run
      active = true
      timer = setTimeout(fire, delayMs)
    },
    flush: () => {
      if (!task) {
        active = false
        clear()
        return
      }
      fire()
    },
    dispose: () => {
      clear()
      task = null
      active = false
    },
  }
}
