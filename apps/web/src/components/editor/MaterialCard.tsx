import { mediaThumbUrl } from '../../api/client'
import type { MaterialItem } from '../../api/types'
import { Icon } from '../ui/Icon'

export interface MaterialCardProps {
  material: MaterialItem
  neededFrames: number
  selected?: boolean
  current?: boolean
  variant?: 'card' | 'rec'
  onSelect: () => void
}

function loopText(material: MaterialItem, neededFrames: number): string {
  if (!neededFrames || material.frames >= neededFrames) return ''
  return `循环 ${Math.max(2, Math.ceil(neededFrames / material.frames))} 次`
}

function metaText(material: MaterialItem, current: boolean): string {
  const base = `${material.duration_sec.toFixed(1)}s`
  // 卡片下面不再显示分类（如「利益点」）；只保留「当前」标记，方便认出正在用的那条。
  return current ? `${base} · 当前` : base
}

export function MaterialCard(props: MaterialCardProps) {
  const { material, neededFrames, selected, current, variant = 'card', onSelect } = props
  const loop = loopText(material, neededFrames)
  const classes = ['ed-mat', variant === 'rec' ? 'ed-mat-rec' : '', selected ? 'on' : '']
    .filter(Boolean)
    .join(' ')
  return (
    <button type="button" className={classes} onClick={onSelect} title={material.filename}>
      <span
        className="ed-mat-thumb"
        style={{ backgroundImage: `url("${mediaThumbUrl(material.asset_id, 1, 240, material.content_hash)}")` }}
      >
        {loop && <span className="ed-mat-flag">{loop}</span>}
      </span>
      {selected && (
        <span className="ed-mat-check">
          <Icon name="check" size={11} />
        </span>
      )}
      <span className="ed-mat-body">
        <strong>{material.filename}</strong>
        <small>{metaText(material, Boolean(current))}</small>
      </span>
    </button>
  )
}
