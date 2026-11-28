import type { MaterialSort } from '../../api/types'
import { Icon } from '../ui/Icon'
import { SORT_OPTIONS } from './materialMeta'

function SearchBox({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <div className="searchbox">
      <Icon name="search" size={15} />
      <input
        value={value}
        placeholder="搜文件名 / 画面描述 / 标签，比如「久坐」「对镜」"
        onChange={(event) => onChange(event.target.value)}
      />
      {value && (
        <button type="button" className="search-clear" aria-label="清空搜索" onClick={() => onChange('')}>
          <Icon name="x" size={13} />
        </button>
      )}
    </div>
  )
}

function FilterChip({ label, active, title, onClick }: {
  label: string
  active: boolean
  title?: string
  onClick: () => void
}) {
  return (
    <button type="button" className={`fchip${active ? ' on' : ''}`} title={title} onClick={onClick}>
      {label}
    </button>
  )
}

function FilterChips({ unprofiledOnly, unprofiledCount, onClear, onUnprofiled }: {
  unprofiledOnly: boolean
  unprofiledCount: number
  onClear: () => void
  onUnprofiled: () => void
}) {
  return (
    <>
      <FilterChip label="全部" active={!unprofiledOnly} onClick={onClear} />
      <FilterChip label={`未画像 ${unprofiledCount}`} active={unprofiledOnly} onClick={onUnprofiled} />
    </>
  )
}

function SortSelect({ value, onChange }: { value: MaterialSort; onChange: (sort: MaterialSort) => void }) {
  return (
    <select
      className="select-mini sort-select"
      aria-label="排序"
      value={value}
      onChange={(event) => onChange(event.target.value as MaterialSort)}
    >
      {SORT_OPTIONS.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  )
}

export interface LibraryToolbarProps {
  searchInput: string
  unprofiledOnly: boolean
  sort: MaterialSort
  unprofiledCount: number
  onSearch: (value: string) => void
  onToggleUnprofiled: () => void
  onClearFilters: () => void
  onSort: (sort: MaterialSort) => void
}

export function LibraryToolbar(props: LibraryToolbarProps) {
  return (
    <div className="lib-toolbar">
      <SearchBox value={props.searchInput} onChange={props.onSearch} />
      <FilterChips
        unprofiledOnly={props.unprofiledOnly}
        unprofiledCount={props.unprofiledCount}
        onClear={props.onClearFilters}
        onUnprofiled={props.onToggleUnprofiled}
      />
      <SortSelect value={props.sort} onChange={props.onSort} />
    </div>
  )
}
