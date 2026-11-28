/** 界面上的时间/文件大小/帧秒换算。帧率可能是 "30000/1001" 这种分数，统一走 parseFps。 */

const MINUTE_SEC = 60
const HOUR_SEC = 3600
const SIZE_UNITS = ['B', 'KB', 'MB', 'GB']
const MILLIS_PER_DAY = 86_400_000

export function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

export function parseFps(fps: number | string): number {
  if (typeof fps === 'number') return fps > 0 ? fps : 30
  const [numerator, denominator] = fps.split('/')
  const value = Number(numerator) / Number(denominator ?? 1)
  return Number.isFinite(value) && value > 0 ? value : 30
}

export function framesToSec(frame: number, fps: number | string): number {
  return frame / parseFps(fps)
}

export function secToFrames(sec: number, fps: number | string): number {
  return Math.round(sec * parseFps(fps))
}

/** 00:28.6 —— 分析页、编辑器里显示某个时间点用。 */
export function formatTimecode(sec: number): string {
  const safe = Number.isFinite(sec) ? Math.max(0, sec) : 0
  const minutes = Math.floor(safe / MINUTE_SEC)
  const rest = safe - minutes * MINUTE_SEC
  const whole = Math.floor(rest)
  const tenth = Math.floor((rest - whole) * 10)
  return `${pad2(minutes)}:${pad2(whole)}.${tenth}`
}

/** 01:08 —— 显示总时长用，不带小数。 */
export function formatDuration(sec: number): string {
  const total = Math.max(0, Math.round(Number.isFinite(sec) ? sec : 0))
  const hours = Math.floor(total / HOUR_SEC)
  const minutes = Math.floor((total - hours * HOUR_SEC) / MINUTE_SEC)
  const seconds = total % MINUTE_SEC
  const head = hours > 0 ? `${hours}:` : ''
  return `${head}${pad2(minutes)}:${pad2(seconds)}`
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < SIZE_UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  const text = unit === 0 ? String(Math.round(value)) : value.toFixed(1)
  return `${text} ${SIZE_UNITS[unit]}`
}

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
}

function clockOf(date: Date): string {
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

export function formatRelativeTime(iso: string): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const days = Math.round((startOfDay(new Date()) - startOfDay(date)) / MILLIS_PER_DAY)
  if (days <= 0) return `今天 ${clockOf(date)}`
  if (days === 1) return `昨天 ${clockOf(date)}`
  if (days < 7) return `${days} 天前`
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日`
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}
