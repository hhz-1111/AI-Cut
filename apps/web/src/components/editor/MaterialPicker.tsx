import { useEffect } from 'react'
import type { MaterialItem } from '../../api/types'
import { Icon } from '../ui/Icon'
import { MaterialPickerDetail } from './MaterialPickerDetail'
import { MaterialPickerFilters } from './MaterialPickerFilters'
import { MaterialPickerResults } from './MaterialPickerResults'
import { useEscapeKey } from '../../hooks/useEscapeKey'
import { useMaterialPicker } from './useMaterialPicker'

export interface MaterialPickerProps {
  open: boolean
  project: string
  segmentIndex: number
  category: string
  neededFrames: number
  currentFilename: string
  currentAssetId: string
  sourceAsset: string
  initialKeyword: string
  busy: boolean
  onClose: () => void
  onPick: (material: MaterialItem) => void
}

function PickerHead(props: MaterialPickerProps) {
  return (
    <div className="mp-head">
      <div>
        <h3>给第 {props.segmentIndex + 1} 段挑素材</h3>
        <p>只能选「{props.project}」项目 · 从当前分类开始找，也可以翻别的分类</p>
      </div>
      <div className="mp-meta">
        {props.category && <span className="chip chip-c5">{props.category}</span>}
        <span className="chip">当前：{props.currentFilename || '还没选'}</span>
      </div>
      <div className="spacer" />
      <button type="button" className="dlg-close" onClick={props.onClose} aria-label="关闭">
        <Icon name="x" />
      </button>
    </div>
  )
}

export function MaterialPicker(props: MaterialPickerProps) {
  const picker = useMaterialPicker({
    project: props.project,
    category: props.category,
    neededFrames: props.neededFrames,
    sourceAsset: props.sourceAsset,
    initialKeyword: props.initialKeyword,
    currentAssetId: props.currentAssetId,
  })

  useEscapeKey(props.open, props.onClose)
  useEffect(() => {
    if (!props.open) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = previous
    }
  }, [props.open])

  if (!props.open) return null
  return (
    <div className="mp-overlay" onClick={props.onClose}>
      <div className="mp-picker" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <PickerHead {...props} />
        <div className="mp-body">
          <MaterialPickerFilters
            filters={picker.filters}
            facets={picker.facets}
            onPatch={picker.patch}
            onToggleSwitch={picker.toggleSwitch}
          />
          <MaterialPickerResults
            keyword={picker.keyword}
            onKeyword={picker.setKeyword}
            sort={picker.filters.sort}
            onSort={(sort) => picker.patch({ sort })}
            feed={picker.feed}
            neededFrames={props.neededFrames}
            currentAssetId={props.currentAssetId}
            selectedId={picker.selected?.asset_id ?? ''}
            onSelect={picker.setSelected}
          />
          <MaterialPickerDetail
            material={picker.selected}
            neededFrames={props.neededFrames}
            busy={props.busy}
            onUse={props.onPick}
          />
        </div>
      </div>
    </div>
  )
}
