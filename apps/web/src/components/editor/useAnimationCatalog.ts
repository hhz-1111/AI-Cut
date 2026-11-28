/** 字幕入场动画的预设表：进程内只拉一次，面板和成片预览共用。 */

import { useEffect, useState } from 'react'
import { getSubtitleAnimations } from '../../api/clientSubtitles'
import type { AnimationCatalog } from '../../api/types'

export function useAnimationCatalog(): AnimationCatalog | null {
  const [catalog, setCatalog] = useState<AnimationCatalog | null>(null)
  useEffect(() => {
    let alive = true
    getSubtitleAnimations()
      .then((data) => { if (alive) setCatalog(data) })
      .catch(() => undefined)
    return () => { alive = false }
  }, [])
  return catalog
}
