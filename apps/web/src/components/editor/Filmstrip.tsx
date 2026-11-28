/** 原片缩略图条：把整条片子按「可视区宽度」切成等宽小格，一格代表一小段时间。
 *
 * 取样格子数只看可视区宽度（窗口/停靠变），**不看胶片自己的宽度**：
 * 胶片宽度是缩放后的显示比例，跟着它算格子数的话，每动一档缩放整条 t_sec 都变、
 * 缩略图全部重新请求（用户反馈的"缩放卡"）。取样不变，缩放只是把格子拉宽。
 */

import { memo, useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { mediaThumbUrl } from '../../api/mediaUrls'
import { useMediaVersions } from '../../hooks/useMediaVersions'
import { cutsOf, sourceSecOfTimeline, type ClipMap } from './useFilmPlayback'
import { useSpriteStrip } from './useSpriteStrip'

/** 每格请求的像素宽：按 2 倍屏取，再大就是白白多传图。 */
const REQUEST_WIDTH = 96
/** 格子太碎会同时打几十个抽帧请求，给个上限。 */
const MAX_TILES = 80
const MIN_TILE_WIDTH = 18
/** 尺寸连续变化（拖窗口/拖分隔条）时，等停手 150ms 再按最终尺寸取样。 */
const SAMPLE_DEBOUNCE_MS = 150

export interface FilmstripProps {
  assetId: string
  totalSec: number
  /** 轨道高度，决定每格宽度（保持画面宽高比，不压扁）。 */
  laneHeightPx: number
  aspect: number
  /** 原片下过刀时传：取样帧要按 clips 查回源片，否则抽到的是删掉那一段。 */
  clipMap?: ClipMap | null
}

function tileTimes(totalSec: number, count: number): number[] {
  if (count <= 0 || totalSec <= 0) return []
  return Array.from({ length: count }, (_, index) => ((index + 0.5) / count) * totalSec)
}

/**
 * 取样用的宽度：取时间轴可视区（`.ed-tl-scroll`）的宽度，而不是胶片自己的宽度。
 * 胶片宽度 = 可视区 × 缩放，缩放时它变；格子数跟着它变就会整条重新取样 + 全部重新请求。
 */
function useSampleWidth(ref: RefObject<HTMLDivElement | null>): number {
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const node = ref.current
    if (!node) return
    const target = node.closest<HTMLElement>('.ed-tl-scroll') ?? node
    setWidth(target.clientWidth)
    let timer = 0
    const observer = new ResizeObserver(() => {
      window.clearTimeout(timer)
      timer = window.setTimeout(() => setWidth(target.clientWidth), SAMPLE_DEBOUNCE_MS)
    })
    observer.observe(target)
    return () => {
      window.clearTimeout(timer)
      observer.disconnect()
    }
  }, [ref])
  return width
}

/** 尺寸类参数停手 150ms 后才生效：拖窗口时不要按中间每一帧的宽度重取样。 */
function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms)
    return () => window.clearTimeout(timer)
  }, [ms, value])
  return settled
}

function FilmstripInner({ assetId, totalSec, laneHeightPx, aspect, clipMap }: FilmstripProps) {
  const ref = useRef<HTMLDivElement>(null)
  const mediaVersions = useMediaVersions(assetId ? [assetId] : [])
  // 没切点时换算就是恒等（源片秒 = 成片秒），跟改之前抽的帧一模一样。
  const cut = useMemo(() => cutsOf(clipMap), [clipMap])
  const heightPx = useDebounced(laneHeightPx, SAMPLE_DEBOUNCE_MS)
  const width = useSampleWidth(ref)
  const tileWidth = Math.max(MIN_TILE_WIDTH, Math.round(heightPx * aspect))
  const count = width > 0 ? Math.min(MAX_TILES, Math.ceil(width / tileWidth)) : 0
  const times = useMemo(() => tileTimes(totalSec, count), [count, totalSec])
  const sourceTimes = useMemo(
    () => times.map((timelineSec) => sourceSecOfTimeline(cut, 0, timelineSec)),
    [cut, times],
  )
  // 优先一次 sprite 请求拿整条胶片；有切点时取样点按 clips 重映射，必须逐格单张。
  const sprite = useSpriteStrip({
    assetId,
    count,
    totalSec,
    aspect,
    enabled: !cut,
  })
  const showSprite = Boolean(sprite.url) && !sprite.failed

  return (
    <div ref={ref} className="ed-film" aria-hidden="true">
      {showSprite && sprite.url ? (
        // 一张图横排 count 格：铺满容器，每格比例由服务端 scale+crop 保证（缩放只拉宽格子）。
        <img
          className="ed-film-img ed-film-sprite"
          src={sprite.url}
          alt=""
          draggable={false}
          decoding="async"
          style={{ objectFit: 'fill', display: sprite.loading ? 'none' : 'block' }}
          onLoad={sprite.onLoad}
          onError={sprite.onError}
        />
      ) : (
        sourceTimes.map((sourceSec, index) => (
          <span className="ed-film-tile" key={index}>
            {assetId && (
              <img
                className="ed-film-img"
                src={mediaThumbUrl(assetId, sourceSec, REQUEST_WIDTH, mediaVersions[assetId])}
                alt=""
                draggable={false}
                loading="lazy"
                decoding="async"
                onError={(event) => {
                  event.currentTarget.style.visibility = 'hidden'
                }}
              />
            )}
          </span>
        ))
      )}
    </div>
  )
}

/** 缩放时父组件会重渲染（胶片区域宽度变了），但取样参数没变 —— memo 掉省一遍 render。 */
export const Filmstrip = memo(FilmstripInner)
