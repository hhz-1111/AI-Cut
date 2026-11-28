/** 预览画质状态：URL ?previewQuality= > localStorage > 默认 540（非法值忽略）。 */

import { createContext, useContext } from 'react'
import { PREVIEW_QUALITIES, PREVIEW_QUALITY_KEY, type PreviewQuality } from '../../api/mediaUrls'
import { readUrlOrStored } from '../../lib/urlFlag'

export interface PreviewQualityState {
  quality: PreviewQuality
  setQuality: (next: PreviewQuality) => void
}

export const QualityContext = createContext<PreviewQualityState | null>(null)

export function normalizeQuality(value: unknown): PreviewQuality | null {
  const number = Number(value)
  return PREVIEW_QUALITIES.includes(number as PreviewQuality)
    ? number as PreviewQuality : null
}

export function readPreviewQuality(): PreviewQuality {
  return readUrlOrStored(PREVIEW_QUALITY_KEY, normalizeQuality) ?? 540
}

/** 写 localStorage + 当前 URL；URL 参数方便测试时直接覆盖。 */
export function writePreviewQuality(quality: PreviewQuality): void {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(PREVIEW_QUALITY_KEY, String(quality))
  const url = new URL(window.location.href)
  url.searchParams.set(PREVIEW_QUALITY_KEY, String(quality))
  window.history.replaceState(null, '', url)
}

export function usePreviewQuality(): PreviewQualityState {
  const value = useContext(QualityContext)
  if (!value) throw new Error('预览画质设置必须在 PreviewQualityProvider 里使用')
  return value
}
