/** 花字样式表：进程内只拉一次（面板和预览共用）。 */

import { useEffect, useState } from 'react'
import { getSubtitleHuaziStyles } from '../../api/clientSubtitles'
import type { HuaziCatalog } from '../../api/typesHuazi'

export function useHuaziCatalog(): HuaziCatalog | null {
  const [catalog, setCatalog] = useState<HuaziCatalog | null>(null)
  useEffect(() => {
    let alive = true
    getSubtitleHuaziStyles()
      .then((data) => { if (alive) setCatalog(data) })
      .catch(() => undefined)
    return () => { alive = false }
  }, [])
  return catalog
}
