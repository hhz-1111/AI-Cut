/** 批量缩略图（sprite）的 URL：一张图横排 N 格，前端按格宽切。 */

import { withQuery } from './query'
import { encodeAssetId } from './mediaUrls'

/** 每格请求像素宽：和单张缩略图一致（按 2 倍屏取）。 */
export const SPRITE_TILE_WIDTH = 96
/** 胶片格子复用同一套解码/缓存，格高至少给这么多，太矮看不出画面。 */
export const SPRITE_TILE_MIN_HEIGHT = 18

/** 画面的高宽比（9/16 竖屏）→ 一格应请求多少像素高；和服务端 scale+crop 对齐。 */
export function spriteTileHeight(aspect: number): number {
  const safe = Number.isFinite(aspect) && aspect > 0.05 ? aspect : 9 / 16
  return Math.max(SPRITE_TILE_MIN_HEIGHT, Math.round(SPRITE_TILE_WIDTH / safe))
}

export interface SpriteQuery {
  /** 横排几格（服务端等距取帧）。 */
  count: number
  /** 取帧区间的终点（秒）；胶片就是整条片长。 */
  toSec: number
  fromSec?: number
  /** 素材内容版本，只用于浏览器缓存失效（和服务端 key 无关）。 */
  version?: string
  tileWidth?: number
  tileHeight?: number
}

export function mediaSpriteUrl(assetId: string, query: SpriteQuery): string {
  const params = new URLSearchParams()
  params.set('count', String(query.count))
  if (query.fromSec !== undefined) params.set('from_sec', String(query.fromSec))
  params.set('to_sec', String(query.toSec))
  params.set('width', String(query.tileWidth ?? SPRITE_TILE_WIDTH))
  params.set('height', String(query.tileHeight ?? spriteTileHeight(9 / 16)))
  if (query.version) params.set('v', query.version)
  return withQuery(`/api/media/${encodeAssetId(assetId)}/sprite`, params)
}
