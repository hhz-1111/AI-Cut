/**
 * 预览 GPU 特效的开关（**一处真源**）：flag 解析 + WebGL2 探测。
 *
 * 渲染器（`effectGlRenderer` / `huaziGlRenderer`）、图层、预览请求都从这里 import，
 * 别再各自实现一套。
 *
 * 默认 **auto**：有 WebGL2 就请求 GL；上下文创建失败或运行中丢失，由图层自己回退 2D
 * （见 `SubtitleEffectLayer` / `SubtitleHuaziLayer` 的 glDead 分支）。
 *
 * 优先级（高 → 低）：URL `?gpuEffects=` > localStorage `gpuEffects` > `auto`。
 * URL 是**临时覆盖**（测试/排障），不写 localStorage；localStorage 只由用户显式选择写入。
 * 取值 `on | off | auto`，大小写不敏感，非法值当"没写"、往下一级取。
 */

import { readUrlOrStored } from '../../lib/urlFlag'

export type GpuEffectsMode = 'on' | 'off' | 'auto'

const DEFAULT_MODE: GpuEffectsMode = 'auto'
// URL 参数和 localStorage 用同一个键：readUrlOrStored 先查 URL 再查存储。
const QUERY_KEY = 'gpuEffects'

/** 只缓存**成功**结果：失败可能是临时的（驱动/沙箱），每次重试才能在恢复后回到 GL。 */
let webgl2ProbeOk = false

/** 归一化外部输入；不是 on/off/auto 就返回 null（= 当没写）。 */
export function normalizeGpuEffectsMode(value: string | null | undefined): GpuEffectsMode | null {
  const mode = (value ?? '').trim().toLowerCase()
  if (mode === 'on' || mode === 'off' || mode === 'auto') return mode
  return null
}

/** 纯解析：只吃两个字符串、不碰 window，方便页面脚本直接断言优先级。 */
export function resolveGpuEffectsMode(query: string | null,
                                      stored: string | null): GpuEffectsMode {
  return normalizeGpuEffectsMode(query)
    ?? normalizeGpuEffectsMode(stored)
    ?? DEFAULT_MODE
}

/** 这次预览要不要走 GL：off 绝不走；on 强制走（失败由图层回退，正好测回退路径）。 */
export function gpuEffectsRequested(): boolean {
  const mode = readUrlOrStored(QUERY_KEY, normalizeGpuEffectsMode) ?? DEFAULT_MODE
  if (mode === 'on') return true
  if (mode === 'off') return false
  return webgl2Available()
}

/** 探测 WebGL2 是否可用；只探测一次成功（失败下次重试）。 */
export function webgl2Available(): boolean {
  if (webgl2ProbeOk) return true
  try {
    const canvas = document.createElement('canvas')
    const gl = canvas.getContext('webgl2')
    if (!gl) return false
    // 探测用的上下文立刻释放：浏览器同时存在的 GL 上下文有上限，别占着
    gl.getExtension('WEBGL_lose_context')?.loseContext()
    webgl2ProbeOk = true
    return true
  } catch {
    return false
  }
}
