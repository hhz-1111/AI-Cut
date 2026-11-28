/** 预览画质选择器（Provider 放在这里，状态/hook 见 previewQuality.ts）。 */

import { useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import type { PreviewQuality } from '../../api/mediaUrls'
import {
  QualityContext, readPreviewQuality, writePreviewQuality,
} from './previewQuality'

export function PreviewQualityProvider({ children }: { children: ReactNode }) {
  const [quality, setQualityState] = useState<PreviewQuality>(readPreviewQuality)
  const setQuality = useCallback((next: PreviewQuality) => {
    setQualityState(next)
    writePreviewQuality(next)
  }, [])
  const value = useMemo(() => ({ quality, setQuality }), [quality, setQuality])
  return <QualityContext.Provider value={value}>{children}</QualityContext.Provider>
}

export function PreviewQualitySelect() {
  const { quality, setQuality } = useContext(QualityContext)!
  return (
    <select
      className="ed-tl-quality"
      title="预览画质：流畅 / 清晰 / 原画质"
      aria-label="预览画质"
      value={quality}
      onChange={(event) => setQuality(Number(event.target.value) as PreviewQuality)}
    >
      <option value={540}>流畅</option>
      <option value={720}>清晰</option>
      <option value={1080}>原画质</option>
    </select>
  )
}
