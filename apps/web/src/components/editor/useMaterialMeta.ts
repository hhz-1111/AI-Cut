/** 素材元数据按 asset_id 拉取 + 进程内缓存：重选时段要知道素材自己的 fps / 总帧数。
 *  拿不到就是拿不到（srcFps 留 null，UI 禁用重选），绝不拿工程 fps 猜。
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import { getMaterialMeta } from '../../api/client'
import type { MaterialItem } from '../../api/types'
import { parseFps } from '../../lib/format'

export interface MaterialMeta {
  fps: number
  frames: number
  contentHash: string
  filename: string
  width: number
  height: number
}

/** 失败后隔多久允许再问（同一会话别打爆接口）。 */
const RETRY_MS = 5000
const cache = new Map<string, MaterialMeta>()
const inFlight = new Map<string, Promise<MaterialMeta | null>>()
const failedAt = new Map<string, number>()

function toMeta(item: MaterialItem): MaterialMeta {
  const fps = parseFps(item.fps)
  return {
    fps: fps > 0 ? fps : 0,
    frames: Math.max(0, Number(item.frames) || 0),
    contentHash: item.content_hash ?? '',
    filename: item.filename,
    width: item.width,
    height: item.height,
  }
}

async function load(assetId: string): Promise<MaterialMeta | null> {
  const cached = cache.get(assetId)
  if (cached) return cached
  const running = inFlight.get(assetId)
  if (running) return running
  const job = getMaterialMeta(assetId)
    .then((item) => {
      const meta = toMeta(item)
      if (meta.fps > 0 && meta.frames > 0) cache.set(assetId, meta)
      return meta
    })
    .catch(() => {
      failedAt.set(assetId, Date.now())
      return null
    })
    .finally(() => {
      inFlight.delete(assetId)
    })
  inFlight.set(assetId, job)
  return job
}

export interface MaterialMetaInfo {
  meta: Record<string, MaterialMeta>
  /** 单条补拉（右键菜单点开时用）；拿不到返回 null。 */
  ensure: (assetId: string) => Promise<MaterialMeta | null>
  retry: () => void
}

export function useMaterialMeta(assetIds: string[]): MaterialMetaInfo {
  const key = [...new Set(assetIds.filter(Boolean))].sort().join('\n')
  const ids = useMemo(() => (key ? key.split('\n') : []), [key])
  const [version, setVersion] = useState(0)

  useEffect(() => {
    const now = Date.now()
    const missing = ids.filter((assetId) => !cache.has(assetId)
      && (!failedAt.has(assetId) || now - (failedAt.get(assetId) ?? 0) > RETRY_MS))
    if (missing.length === 0) return
    let alive = true
    void Promise.all(missing.map(load)).then(() => {
      if (alive) setVersion((value) => value + 1)
    })
    return () => { alive = false }
  }, [ids, version])

  const meta = useMemo(() => {
    void version
    const out: Record<string, MaterialMeta> = {}
    for (const assetId of ids) {
      const found = cache.get(assetId)
      if (found) out[assetId] = found
    }
    return out
  }, [ids, version])

  const ensure = useCallback((assetId: string) => load(assetId), [])
  const retry = useCallback(() => setVersion((value) => value + 1), [])

  return { meta, ensure, retry }
}
