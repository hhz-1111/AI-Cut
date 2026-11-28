import { mediaFileUrl, mediaThumbUrl } from '../../api/client'
import type { MaterialItem } from '../../api/types'
import { framesToSec, parseFps } from '../../lib/format'
import { Icon } from '../ui/Icon'

export interface MaterialPickerDetailProps {
  material: MaterialItem | null
  neededFrames: number
  busy: boolean
  onUse: (material: MaterialItem) => void
}

function secondsOf(frames: number, fps: string): string {
  return framesToSec(frames, parseFps(fps)).toFixed(1)
}

function LoopHint({ material, neededFrames }: { material: MaterialItem; neededFrames: number }) {
  const materialSec = material.duration_sec
  const neededSec = framesToSec(neededFrames, parseFps(material.fps))
  if (material.frames >= neededFrames) {
    return (
      <div className="mp-use ok">
        <Icon name="check" size={14} />
        够长：这条 {materialSec.toFixed(1)} 秒，铺满这段不用循环
      </div>
    )
  }
  const loops = Math.max(2, Math.ceil(neededFrames / Math.max(1, material.frames)))
  return (
    <div className="mp-use warn">
      <Icon name="warning" size={14} />
      这条只有 {materialSec.toFixed(1)} 秒，这段要 {neededSec.toFixed(1)} 秒，会循环 {loops} 次
    </div>
  )
}

function TrimHint({ material, neededFrames }: { material: MaterialItem; neededFrames: number }) {
  if (material.frames <= neededFrames) return null
  const takeSec = framesToSec(neededFrames, parseFps(material.fps))
  const dropSec = framesToSec(material.frames - neededFrames, parseFps(material.fps))
  return (
    <div className="mp-use">
      <Icon name="info" size={14} />
      只用前 {takeSec.toFixed(1)} 秒；多出来的 {dropSec.toFixed(1)} 秒会自动裁掉
    </div>
  )
}

export function MaterialPickerDetail(props: MaterialPickerDetailProps) {
  const { material, neededFrames, busy, onUse } = props
  if (!material) {
    return (
      <aside className="mp-detail">
        <div className="mp-detail-empty">点一张素材看详情</div>
      </aside>
    )
  }
  return (
    <aside className="mp-detail">
      <div className="mp-detail-scroll">
        <video
          className="mp-video"
          src={mediaFileUrl(material.asset_id, undefined, material.content_hash)}
          poster={mediaThumbUrl(material.asset_id, 1, 480, material.content_hash)}
          controls
          preload="none"
        />
        <h4>{material.filename}</h4>
        <div className="mp-kv">
          <span>{material.duration_sec.toFixed(1)}s</span>
          <span>
            {material.width}×{material.height}
          </span>
        </div>
        <LoopHint material={material} neededFrames={neededFrames} />
        <TrimHint material={material} neededFrames={neededFrames} />
      </div>
      <div className="mp-detail-foot">
        <button
          type="button"
          className="btn btn-sm btn-primary"
          disabled={busy}
          onClick={() => onUse(material)}
        >
          用这条
          <Icon name="check" />
        </button>
      </div>
    </aside>
  )
}

/** 素材卡片/详情里的秒数统一保留一位；这里留个导出给别的组件用。 */
export { secondsOf }
