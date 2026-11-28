/** 方向键微调是合并写回：keyup/失焦/切页/卸载前把挂起的那次写掉，最多晚 200ms，但绝不丢。 */

import { useEffect } from 'react'
import type { NudgeBatch } from '../../lib/nudgeBatch'

export function useNudgeFlush(nudgeBatch: NudgeBatch): void {
  useEffect(() => {
    const flush = () => nudgeBatch.flush()
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') nudgeBatch.flush()
    }
    window.addEventListener('keyup', flush)
    window.addEventListener('blur', flush)
    window.addEventListener('pagehide', flush)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      window.removeEventListener('keyup', flush)
      window.removeEventListener('blur', flush)
      window.removeEventListener('pagehide', flush)
      document.removeEventListener('visibilitychange', onVisibility)
      nudgeBatch.flush()
    }
  }, [nudgeBatch])
}
