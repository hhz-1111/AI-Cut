/**
 * 素材原生帧 ↔ 素材秒的换算口径（重选时段/预览/缩略图/循环提示共用）。
 *
 * 约定（见 docs/plans/BROLL_SOURCE_RESELECT_TIME_2026-11-28.md §4）：
 * - 入点 `srcInFrame` 一律是**素材原生帧**（和出片 `trim=start_frame` 一致）；
 * - 区间长度用工程帧、工程 fps，只在"要多少素材帧"时换算；
 * - 素材 fps 拿不到就返回 null / 保守值，**不拿工程 fps 猜** —— 猜出来的秒数
 *   会让预览和出片差一截（素材 30fps、工程 25fps 时差 20%）。
 */

/** 素材原生帧率：非法/缺失一律 null。 */
export function normalizeSrcFps(value: unknown): number | null {
  const fps = Number(value)
  return Number.isFinite(fps) && fps > 0 ? fps : null
}

/** 素材原生帧 → 素材秒；素材 fps 未知返回 null。 */
export function sourceSecOfFrame(frame: number, srcFps: number | null): number | null {
  const fps = normalizeSrcFps(srcFps)
  if (fps === null) return null
  return Math.max(0, Math.round(frame)) / fps
}

/** 区间需要多少素材原生帧：round(区间工程帧数 × 素材 fps / 工程 fps)。 */
export function materialFramesOf(projectFrames: number, projectFps: number,
                                 srcFps: number): number {
  const fps = projectFps > 0 ? projectFps : 25
  return Math.max(1, Math.round(Math.max(0, projectFrames) * srcFps / fps))
}

/**
 * 从入点循环到素材尾：把"距段起点多少秒"映射成素材内秒。
 *
 * 出片是 `trim=start_frame=入点` 之后循环**剩下那段**（`graph._material_chain`），
 * 预览必须同一口径；以前按整条素材取模，素材多的地方会和成片差一截。
 * 素材还没加载出 duration 时先停在入点。
 */
export function loopFromInSec(secFromStart: number, inSec: number,
                              durationSec: number): number {
  const start = Math.max(0, inSec)
  if (!(durationSec > 0)) return start
  if (start >= durationSec) return durationSec
  const span = durationSec - start
  if (span <= 1e-6) return start
  const offset = ((secFromStart % span) + span) % span
  return start + offset
}

export interface LoopCountInput {
  /** 区间有多长（工程帧） */
  projectFrames: number
  projectFps: number
  srcInFrame: number
  /** 素材原生 fps；null = 未知 */
  srcFps: number | null
  /** 素材原生总帧；null = 未知 */
  srcFrames: number | null
}

/**
 * 循环次数（这段要播几遍素材）：需要的素材帧 / 从入点起还剩的素材帧。
 *
 * 和出片 `loop_times` 的"是否要循环"同口径（ceil）；1 = 不用循环。
 * fps 或总帧未知时返回 null —— 调用方别显示一个猜出来的次数。
 */
export function loopCountOf(input: LoopCountInput): number | null {
  const { projectFrames, projectFps, srcInFrame, srcFps, srcFrames } = input
  if (srcFps === null || srcFrames === null || srcFrames <= 0) return null
  const need = materialFramesOf(projectFrames, projectFps, srcFps)
  const remaining = srcFrames - Math.max(0, Math.round(srcInFrame))
  if (remaining <= 0) return null
  return Math.max(1, Math.ceil(need / remaining))
}

/** 预览节点键：同一素材不同入点必须各挂一路 video（否则双缓冲会跳错帧）。 */
export function previewKeyOf(assetId: string, srcInFrame: number): string {
  return `${assetId}@${Math.max(0, Math.round(srcInFrame))}`
}
