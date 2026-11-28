import { useEffect, useMemo, useState } from 'react'
import type { MaterialItem, MaterialQuery } from '../../api/types'
import { useMaterials } from '../../hooks/useMaterials'
import type { SegmentView } from './editorModel'
import { MaterialQuickList } from './MaterialQuickList'
import { Icon } from '../ui/Icon'

export interface MaterialPanelProps {
  project: string
  segment: SegmentView
  sourceAsset: string
  busy: boolean
  onOpenAll: (keyword: string) => void
  onUse: (material: MaterialItem) => void
  onUnskip: () => void
}

function KeepHint({ segment, onUnskip }: { segment: SegmentView; onUnskip: () => void }) {
  return (
    <div className="ed-keep-hint">
      <Icon name="info" size={13} />
      <span>第 {segment.index + 1} 段保留原空镜，成片里还是原片画面。</span>
      <button type="button" className="btn btn-sm" onClick={onUnskip}>
        恢复替换
      </button>
    </div>
  )
}

function MissingHint() {
  return (
    <div className="ed-keep-hint warn">
      <Icon name="info" size={13} />
      <span>这段是手动添加的区间，还没选素材。从下面挑一条就能写进时间轴；选好之前只在本地，刷新会丢。</span>
    </div>
  )
}

interface PanelIntroProps {
  segment: SegmentView
  keyword: string
  onKeyword: (keyword: string) => void
  onOpenAll: (keyword: string) => void
}

function PanelIntro(props: PanelIntroProps) {
  const { segment, keyword, onKeyword, onOpenAll } = props
  const category = segment.category || segment.sourceCategory || segment.categoryShort
  return (
    <>
      <div className="ed-panel-title">
        <h3>
          第 {segment.index + 1} 段
          {category ? ` · ${category}` : ''}
        </h3>
      </div>
      <div className="searchbox ed-panel-search">
        <Icon name="search" />
        <input
          value={keyword}
          placeholder="搜文件名 / 画面 / 标签"
          onChange={(event) => onKeyword(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') onOpenAll(keyword)
          }}
        />
      </div>
      <div className="ed-rec-head">
        <span>素材</span>
        <button type="button" onClick={() => onOpenAll(keyword)}>
          更多空镜 →
        </button>
      </div>
    </>
  )
}

function PanelFoot() {
  return null
}

interface PanelActionsProps {
  picked: MaterialItem | null
  busy: boolean
  kept: boolean
  backHref: string
  onUse: (material: MaterialItem) => void
}

function PanelActions(props: PanelActionsProps) {
  const { picked, busy, kept, backHref, onUse } = props
  return (
    <div className="ed-panel-actions">
      <a className="btn btn-sm" href={backHref}>
        素材库管理
      </a>
      <button
        type="button"
        className="btn btn-sm btn-dark"
        disabled={!picked || busy || kept}
        onClick={() => picked && onUse(picked)}
      >
        用这条
        <Icon name="check" />
      </button>
    </div>
  )
}

export function MaterialPanel(props: MaterialPanelProps) {
  const { project, segment, sourceAsset, busy, onOpenAll, onUse, onUnskip } = props
  const [keyword, setKeyword] = useState('')
  const [pickedId, setPickedId] = useState('')
  // 优先当前素材自己的分类（用户点了哪类素材，右边就显示哪类库）；
  // 旧计划/还没选素材时才退回原片大类。
  const category = segment.category || segment.sourceCategory || ''
  const query = useMemo<MaterialQuery>(
    () => ({
      project,
      category: category || undefined,
      exclude: sourceAsset || undefined,
      limit: 9,
      sort: 'recommended',
    }),
    [project, category, sourceAsset],
  )
  const feed = useMaterials(query)

  useEffect(() => {
    setPickedId('')
  }, [segment.index, segment.category, segment.assetId])

  const picked = feed.items.find((item) => item.asset_id === pickedId) ?? null
  // 带上当前编辑页地址：素材库页会显示“返回到手动精修”。
  const backHref = `#/library?back=${encodeURIComponent(window.location.hash || '#/')}`
  return (
    <>
      <div className="ed-panel-body">
        {segment.kept && <KeepHint segment={segment} onUnskip={onUnskip} />}
        {segment.missingAsset && <MissingHint />}
        <PanelIntro
          segment={segment}
          keyword={keyword}
          onKeyword={setKeyword}
          onOpenAll={onOpenAll}
        />
        <MaterialQuickList
          feed={feed}
          neededFrames={segment.neededFrames}
          currentAssetId={segment.assetId}
          pickedId={pickedId}
          keyword={keyword}
          onPick={setPickedId}
          onOpenAll={onOpenAll}
        />
        <PanelFoot />
      </div>
      <PanelActions
        picked={picked}
        busy={busy}
        kept={segment.kept}
        backHref={backHref}
        onUse={onUse}
      />
    </>
  )
}
