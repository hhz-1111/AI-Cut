import type { MaterialCategoryFacet, MaterialFacets } from '../../api/types'
import { groupByParent, type CategoryNode } from '../../lib/categoryTree'
import type { PickerFilters, PickerSwitch } from './useMaterialPicker'

export interface MaterialPickerFiltersProps {
  filters: PickerFilters
  facets: MaterialFacets | null
  onPatch: (next: Partial<PickerFilters>) => void
  onToggleSwitch: (key: PickerSwitch) => void
}

function FilterSwitch({ on, label, onClick }: { on: boolean; label: string; onClick: () => void }) {
  return (
    <button type="button" className={on ? 'mp-switch on' : 'mp-switch'} onClick={onClick}>
      <span className="sw" />
      {label}
    </button>
  )
}

function CategoryTree({ nodes, selected, onPick }: {
  nodes: CategoryNode[]
  selected: string
  onPick: (name: string) => void
}) {
  return (
    <>
      {nodes.map((node) => (
        <div key={node.name}>
          <button type="button" className={selected === node.name ? 'mp-cat on' : 'mp-cat'}
            title={node.name} onClick={() => onPick(node.name)}>
            {node.name}
            <span className="cnt">{node.count}</span>
          </button>
          {node.children.map((child) => (
            <button key={child.name} type="button"
              className={selected === child.name ? 'mp-cat on' : 'mp-cat'}
              title={child.name} style={{ paddingLeft: 20 }}
              onClick={() => onPick(child.name)}>
              {child.short || child.name}
              <span className="cnt">{child.count}</span>
            </button>
          ))}
        </div>
      ))}
    </>
  )
}

export function MaterialPickerFilters(props: MaterialPickerFiltersProps) {
  const { filters, facets } = props
  const categories: MaterialCategoryFacet[] = facets?.categories?.length
    ? facets.categories
    : filters.category ? [{ name: filters.category, short: filters.category, count: 0 }] : []
  const nodes = groupByParent(categories)
  return (
    <aside className="mp-filters">
      <h5>分类</h5>
      <button type="button" className={filters.category === '' ? 'mp-cat on' : 'mp-cat'}
        onClick={() => props.onPatch({ category: '' })}>
        全部分类
        <span className="cnt">{facets?.total ?? 0}</span>
      </button>
      <CategoryTree nodes={nodes} selected={filters.category}
        onPick={(category) => props.onPatch({ category })} />
      <h5>筛选</h5>
      <FilterSwitch
        on={filters.longEnough}
        label="只看够长的（不循环）"
        onClick={() => props.onToggleSwitch('longEnough')}
      />
    </aside>
  )
}
