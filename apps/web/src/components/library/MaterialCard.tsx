import { useState } from 'react'
import { mediaThumbUrl } from '../../api/client'
import type { MaterialItem } from '../../api/types'
import { addedText, durationText } from './materialMeta'

export interface MaterialCardProps {
  item: MaterialItem
  onOpen: (item: MaterialItem) => void
}

export function MaterialCard({ item, onOpen }: MaterialCardProps) {
  const [thumbFailed, setThumbFailed] = useState(false)

  function open() {
    onOpen(item)
  }

  return (
    <article
      className="lib-card"
      role="button"
      tabIndex={0}
      onClick={open}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') open()
      }}
    >
      <div className={`cover${thumbFailed ? ' cover-fallback' : ''}`}>
        {!thumbFailed && (
          <img
            className="cover-img"
            src={mediaThumbUrl(item.asset_id, 1, 320, item.content_hash)}
            alt=""
            loading="lazy"
            onError={() => setThumbFailed(true)}
          />
        )}
        <div className="badges">
          {item.profiled && <span className="ok">已读懂</span>}
        </div>
        <span className="dur">{durationText(item.duration_sec)}</span>
      </div>
      <div className="body">
        <strong title={item.filename}>{item.filename}</strong>
        <div className="meta">
          <span>{addedText(item)}</span>
        </div>
      </div>
    </article>
  )
}
