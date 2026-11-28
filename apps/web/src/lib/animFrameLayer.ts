/**
 * 烘焙帧序列的公共画法。
 *
 * 花字动画和整行特效层用的是同一套图片协议（帧地址模板 + 定格图 + 裁切块），
 * 所以画法抽在这里共用，别两边各抄一份（改一处两边同步）。
 *
 * 帧图是后端用和出片同一个烘焙器出的，预览按时间取帧看到的就是成片那几帧。
 * 帧图还没解码完时不能直接跳过（那一帧特效整体消失 = 用户看到的"一闪一闪"），
 * 先拿定格图/邻近帧顶上，等图加载好下一帧就恢复。
 */

/** 一段烘焙帧序列的公共形状。 */
export interface AnimFrames {
  /** 动画段（秒），这段之后换成定格图 */
  start_sec: number
  end_sec: number
  fps: number
  frame_count: number
  /** 帧地址模板，`{index}` 换成帧号 */
  frame_url: string
  /** 动画播完后的定格图 */
  still_url: string
  /** 定格图贴到画布上的位置/大小 */
  x: number
  y: number
  w: number
  h: number
  /** 非均匀采样时每帧相对动画起点的秒数；没有就按 fps 均匀取 */
  frame_times?: number[]
  /** 动画帧图自己的裁切块（花字的定格图是整画布，帧图是裁切块） */
  frame_x: number
  frame_y: number
  frame_w: number
  frame_h: number
}

/** 帧地址模板换成具体帧号。 */
export function frameUrlOf(anim: AnimFrames, index: number): string {
  return anim.frame_url.replace('{index}', String(index))
}

/** 当前时刻该显示第几帧：非均匀采样按时间点查，否则按 fps；夹进 [0, frame_count-1]。 */
export function frameIndexAt(anim: AnimFrames, timeSec: number): number {
  const last = Math.max(anim.frame_count - 1, 0)
  const times = anim.frame_times
  if (times && times.length > 0) {
    const relative = timeSec - anim.start_sec
    let low = 0
    let high = Math.min(times.length, last + 1) - 1
    let found = 0
    while (low <= high) {
      const mid = (low + high) >> 1
      if (times[mid] <= relative + 1e-6) {
        found = mid
        low = mid + 1
      } else {
        high = mid - 1
      }
    }
    return Math.min(found, last)
  }
  const raw = Math.floor((timeSec - anim.start_sec) * anim.fps)
  return Math.min(Math.max(raw, 0), last)
}

/** 一张图只建一次 Image；缓存由调用方持有，换行/撤销时才清得掉。
 * `onReady`：图加载完调一次（暂停编辑时不会自动重画，得靠它把新图补上）。 */
export function preloadImage(cache: Map<string, HTMLImageElement>, url: string,
                             onReady?: () => void): void {
  if (cache.has(url)) return
  const image = new Image()
  image.decoding = 'async'
  if (onReady) image.addEventListener('load', onReady, { once: true })
  image.src = url
  cache.set(url, image)
}

/** 一条数据要用到的全部图：静态一张；动画是全部帧 + 定格图。 */
export function urlsOf(item: { image_url: string; anim?: AnimFrames | null }): string[] {
  if (!item.anim) return [item.image_url]
  const urls: string[] = []
  for (let index = 0; index < item.anim.frame_count; index += 1) {
    urls.push(frameUrlOf(item.anim, index))
  }
  urls.push(item.anim.still_url)
  return urls
}

interface LoadedFrame {
  image: HTMLImageElement
  isFrame: boolean
}

/** 取可画的图：动画段只要"当前这一帧"，没解码好就返回 null 等下一帧重试。
 *  不能拿邻近帧顶——金粉/冰雪相邻帧亮度差很大，顶一帧就是用户看到的"闪"。 */
function pickFrame(anim: AnimFrames, index: number | null,
                   cache: Map<string, HTMLImageElement>): LoadedFrame | null {
  const usable = (url: string): HTMLImageElement | null => {
    const image = cache.get(url)
    return image?.complete && image.naturalWidth > 0 ? image : null
  }
  if (index !== null) {
    const exact = usable(frameUrlOf(anim, index))
    return exact ? { image: exact, isFrame: true } : null
  }
  const still = usable(anim.still_url)
  return still ? { image: still, isFrame: false } : null
}

/** 这条动画要用到的帧 + 定格图是不是都解码好了（没全好就别开始播，免得缺帧闪）。 */
export function framesReady(cache: Map<string, HTMLImageElement>,
                            anim: AnimFrames): boolean {
  const urls: string[] = []
  for (let index = 0; index < anim.frame_count; index += 1) {
    urls.push(frameUrlOf(anim, index))
  }
  urls.push(anim.still_url)
  return urls.every((url) => {
    const image = cache.get(url)
    return Boolean(image?.complete && image.naturalWidth > 0)
  })
}

/** 动画段画帧图（裁切块），播完画定格图；动画帧没解码好就不画（不拿别的帧顶）。 */
export function drawAnimFrame(
  context: CanvasRenderingContext2D,
  anim: AnimFrames,
  timeSec: number,
  sx: number,
  sy: number,
  cache: Map<string, HTMLImageElement>,
): void {
  const during = timeSec < anim.end_sec
  const index = during ? frameIndexAt(anim, timeSec) : null
  const loaded = pickFrame(anim, index, cache)
  if (!loaded) return
  const useFrame = loaded.isFrame
  const left = useFrame ? (anim.frame_w ? anim.frame_x : anim.x) : anim.x
  const top = useFrame ? (anim.frame_h ? anim.frame_y : anim.y) : anim.y
  const width = useFrame ? (anim.frame_w || anim.w) : anim.w
  const height = useFrame ? (anim.frame_h || anim.h) : anim.h
  context.drawImage(loaded.image, left * sx, top * sy, width * sx, height * sy)
}
