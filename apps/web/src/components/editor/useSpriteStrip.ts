/** 胶片 sprite：一次请求拿整条胶片的帧；失败回退到逐格单张（N 个 /thumb）。 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  mediaSpriteUrl, SPRITE_TILE_WIDTH, spriteTileHeight,
} from '../../api/mediaSprite'

/** 一格都拼不出来时没必要走批量；和单格行为的切换点。 */
const MIN_SPRITE_COUNT = 2

export interface SpriteStrip {
  /** 批量图 URL；null = 这次不走批量（宽度没量到 / 没有素材 / 指定了取样点）。 */
  url: string | null
  /** 批量请求失败：调用方渲染逐格单张。 */
  failed: boolean
  loading: boolean
  /** 服务端一格的实际像素宽/高（前端按同样比例显示，不拉伸）。 */
  tileWidth: number
  tileHeight: number
  onLoad: () => void
  onError: () => void
}

export interface SpriteStripArgs {
  assetId: string
  /** 要几格；0 = 宽度还没量到，先不请求。 */
  count: number
  /** 取帧区间（成片秒）：胶片是整条片长。 */
  totalSec: number
  /** 画面高宽比，决定每格请求的像素高。 */
  aspect: number
  /** 有切点/取样点不是等距时传 false，保持逐格单张（取样点不能乱改）。 */
  enabled: boolean
}

export function useSpriteStrip(args: SpriteStripArgs): SpriteStrip {
  const { assetId, count, totalSec, aspect, enabled } = args
  const tileHeight = spriteTileHeight(aspect)
  // 刻意不带 `?v=`：内容版本要等 /media/versions 回来，先请求一次再换 URL 会变成两次；
  // sprite 服务端 key 已含内容哈希/mtime，响应又是 must-revalidate，不带版本也不会拿旧图。
  const url = useMemo(() => {
    if (!enabled || !assetId || count < MIN_SPRITE_COUNT || totalSec <= 0) return null
    return mediaSpriteUrl(assetId, {
      count, toSec: totalSec,
      tileWidth: SPRITE_TILE_WIDTH, tileHeight,
    })
  }, [assetId, count, enabled, tileHeight, totalSec])

  const [failed, setFailed] = useState(false)
  const [loaded, setLoaded] = useState(false)
  // 换 URL（切素材/缩放格数变了）就重新等这张图，别把上一次的失败状态带过来。
  useEffect(() => {
    setFailed(false)
    setLoaded(false)
  }, [url])
  const onLoad = useCallback(() => setLoaded(true), [])
  const onError = useCallback(() => setFailed(true), [])

  return {
    url, failed, loading: Boolean(url) && !loaded && !failed,
    tileWidth: SPRITE_TILE_WIDTH, tileHeight, onLoad, onError,
  }
}
