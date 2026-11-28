/** 帧号 ↔ 时间码。内部一律 int 帧；29.97/59.94 用 drop-frame 显示（分号）。 */

import { pad2, parseFps } from './format'

const DROP_RATE = 0.01

export function isDropFrame(fps: number): boolean {
  return Math.abs(fps - 30000 / 1001) < DROP_RATE
    || Math.abs(fps - 60000 / 1001) < DROP_RATE
}

/** 非 drop-frame：HH:MM:SS:FF（FF 按四舍五入后的名义帧率）。 */
function formatNonDrop(frame: number, nominal: number): string {
  const ff = frame % nominal
  const totalSec = Math.floor(frame / nominal)
  const ss = totalSec % 60
  const mm = Math.floor(totalSec / 60) % 60
  const hh = Math.floor(totalSec / 3600)
  return `${pad2(hh)}:${pad2(mm)}:${pad2(ss)}:${pad2(ff)}`
}

/** drop-frame：按 SMPTE 规则跳过每分钟开头 2/4 帧，显示和真实时间对齐。 */
function formatDrop(frame: number, rate: number): string {
  const nominal = Math.round(rate)
  const drop = Math.round(rate * 0.066666)
  const per10Min = Math.round(rate * 600)
  const perMin = nominal * 60 - drop
  let adjusted = frame
  const ten = Math.floor(adjusted / per10Min)
  const rem = adjusted % per10Min
  adjusted += drop * 9 * ten
  if (rem > drop) adjusted += drop * Math.floor((rem - drop) / perMin)
  return formatNonDrop(adjusted, nominal)
}

export function formatFrameTimecode(frame: number, fps: number | string): string {
  const rate = parseFps(fps)
  const safe = Math.max(0, Math.round(frame))
  if (isDropFrame(rate)) return formatDrop(safe, rate)
  return formatNonDrop(safe, Math.round(rate))
}

/** 解析 HH:MM:SS:FF / MM:SS:FF / HH:MM:SS;FF，也接受纯帧号。解析失败返回 null。 */
export function parseFrameTimecode(raw: string, fps: number | string): number | null {
  const text = raw.trim()
  if (!text) return null
  if (/^\d+$/.test(text)) return Number(text)
  const parts = text.split(/[:;]/).map((part) => part.trim())
  if (parts.length < 3) return null
  const nums = parts.map((part) => Number(part))
  if (nums.some((num) => !Number.isFinite(num) || num < 0)) return null
  const rate = parseFps(fps)
  const nominal = Math.round(rate)
  const [hh, mm, ss, ff = 0] = nums
  if (mm >= 60 || ss >= 60 || ff >= nominal) return null
  let total = ((hh * 3600 + mm * 60 + ss) * nominal) + ff
  if (isDropFrame(rate)) {
    const drop = Math.round(rate * 0.066666)
    const totalMinutes = hh * 60 + mm
    total -= drop * (totalMinutes - Math.floor(totalMinutes / 10))
  }
  return Math.max(0, total)
}
