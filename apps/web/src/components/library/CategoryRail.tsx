import { useMemo, useState } from 'react'
import type { LibraryProject } from '../../api/types'
import { groupByParent, type CategoryNode } from '../../lib/categoryTree'
import { railDotColor } from './materialMeta'

interface CategorySectionProps {
  project: LibraryProject | null
  selectedCategory: string
  onSelectCategory: (name: string) => void
}

interface CategoryGroupProps {
  node: CategoryNode
  colorIndex: number
  selected: string
  collapsed: boolean
  onToggle: () => void
  onSelect: (name: string) => void
}

function CategoryRow({ node, colorIndex, selected, collapsed, hasChildren, onToggle, onSelect }: {
  node: CategoryNode
  colorIndex: number
  selected: string
  collapsed: boolean
  hasChildren: boolean
  onToggle: () => void
  onSelect: (name: string) => void
}) {
  return (
    <button
      type="button"
      className={`rail-item${selected === node.name ? ' on' : ''}`}
      title={node.name}
      onClick={() => onSelect(node.name)}
    >
      <span className="rail-dot" style={{ background: railDotColor(colorIndex) }} />
      {hasChildren && (
        <span
          role="button"
          tabIndex={0}
          aria-label={collapsed ? '展开子分类' : '收起子分类'}
          style={{ flex: 'none', width: 10, color: 'var(--ink-4)' }}
          onClick={(event) => { event.stopPropagation(); onToggle() }}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' && event.key !== ' ') return
            event.preventDefault()
            event.stopPropagation()
            onToggle()
          }}
        >
          {collapsed ? '▸' : '▾'}
        </span>
      )}
      <span className="rail-label">{node.name}</span>
      <span className="cnt">{node.count}</span>
    </button>
  )
}

/** 父分类和子分类包成一个 .rail-group：窄屏下整组一起排、一起换行，别被拆散。 */
function CategoryGroup(props: CategoryGroupProps) {
  const { node, colorIndex, selected, collapsed, onToggle, onSelect } = props
  const hasChildren = node.children.length > 0
  const row = (
    <CategoryRow node={node} colorIndex={colorIndex} selected={selected}
      collapsed={collapsed} hasChildren={hasChildren} onToggle={onToggle} onSelect={onSelect} />
  )
  if (!hasChildren) return row
  return (
    <div className="rail-group">
      {row}
      {!collapsed && node.children.map((child) => (
        <button
          key={child.name}
          type="button"
          className={`rail-item rail-child${selected === child.name ? ' on' : ''}`}
          title={child.name}
          onClick={() => onSelect(child.name)}
        >
          <span className="rail-label">{child.short || child.name}</span>
          <span className="cnt">{child.count}</span>
        </button>
      ))}
    </div>
  )
}

function CategorySection({ project, selectedCategory, onSelectCategory }: CategorySectionProps) {
  const nodes = useMemo(() => groupByParent(project?.categories ?? []), [project])
  const [collapsed, setCollapsed] = useState<string[]>([])
  const toggle = (name: string) => setCollapsed((prev) =>
    prev.includes(name) ? prev.filter((item) => item !== name) : [...prev, name])
  return (
    <>
      <h4>分类</h4>
      <button
        type="button"
        className={`rail-item${selectedCategory === '' ? ' on' : ''}`}
        onClick={() => onSelectCategory('')}
      >
        <span className="rail-dot" style={{ background: 'var(--brand)' }} />
        <span className="rail-label">全部素材</span>
        <span className="cnt">{project?.total ?? 0}</span>
      </button>
      {nodes.map((node, index) => (
        <CategoryGroup
          key={node.name}
          node={node}
          colorIndex={index}
          selected={selectedCategory}
          collapsed={collapsed.includes(node.name)}
          onToggle={() => toggle(node.name)}
          onSelect={onSelectCategory}
        />
      ))}
    </>
  )
}

function StatusSection({ project, unprofiledOnly, onToggleUnprofiled, onShowRecent }: {
  project: LibraryProject | null
  unprofiledOnly: boolean
  onToggleUnprofiled: () => void
  onShowRecent: () => void
}) {
  return (
    <>
      <div className="rail-sep" />
      <h4>状态</h4>
      <button
        type="button"
        className={`rail-item${unprofiledOnly ? ' on' : ''}`}
        onClick={onToggleUnprofiled}
      >
        <span className="rail-label">未画像</span>
        <span className="cnt">{project?.unprofiled ?? 0}</span>
      </button>
      <button type="button" className="rail-item" onClick={onShowRecent}>
        <span className="rail-label">最近上传</span>
      </button>
    </>
  )
}

function OrganizeSection({ trashCount, onOpenTrash, onCreateCategory,
                          category, childCount, materialCount, onDeleteCategory }: {
  trashCount: number
  onOpenTrash: () => void
  onCreateCategory: () => void
  category: string
  childCount: number
  materialCount: number
  onDeleteCategory: () => void
}) {
  const [confirming, setConfirming] = useState(false)
  const detail = childCount > 0 ? `${childCount} 个子分类、` : ''
  return (
    <>
      <div className="rail-sep" />
      <h4>整理</h4>
      <button type="button" className="rail-item" onClick={onOpenTrash}>
        <span className="rail-label">回收站</span>
        <span className="cnt">{trashCount}</span>
      </button>
      <button type="button" className="rail-new" onClick={onCreateCategory}>
        + 新建分类
      </button>
      {category ? (
        confirming ? (
          <div className="rail-danger">
            <span>「{category}」下的 {detail}{materialCount} 条素材会全部进回收站（能恢复），确定删分类？</span>
            <div className="row">
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                取消
              </button>
              <button type="button" className="btn btn-sm btn-danger" onClick={onDeleteCategory}>
                确定删
              </button>
            </div>
          </div>
        ) : (
          <button type="button" className="rail-item danger" onClick={() => setConfirming(true)}>
            <span className="rail-label">删除「{category}」</span>
          </button>
        )
      ) : null}
    </>
  )
}

/** 在两层树里按完整路径找节点（父级确认框要用子分类数/素材数）。 */
function findNode(nodes: CategoryNode[], path: string): CategoryNode | null {
  for (const node of nodes) {
    if (node.name === path) return node
    const child = node.children.find((item) => item.name === path)
    if (child) return child
  }
  return null
}

export interface CategoryRailProps {
  project: LibraryProject | null
  selectedCategory: string
  unprofiledOnly: boolean
  trashCount: number
  onSelectCategory: (name: string) => void
  onToggleUnprofiled: () => void
  onShowRecent: () => void
  onOpenTrash: () => void
  onCreateCategory: () => void
  onDeleteCategory: () => void
}

export function CategoryRail(props: CategoryRailProps) {
  const nodes = useMemo(() => groupByParent(props.project?.categories ?? []), [props.project])
  const deleteTarget = props.selectedCategory.includes('/') ? '' : props.selectedCategory
  const selectedNode = deleteTarget ? findNode(nodes, deleteTarget) : null
  return (
    <aside className="card rail">
      <CategorySection
        project={props.project}
        selectedCategory={props.selectedCategory}
        onSelectCategory={props.onSelectCategory}
      />
      <StatusSection
        project={props.project}
        unprofiledOnly={props.unprofiledOnly}
        onToggleUnprofiled={props.onToggleUnprofiled}
        onShowRecent={props.onShowRecent}
      />
      <OrganizeSection
        trashCount={props.trashCount}
        onOpenTrash={props.onOpenTrash}
        onCreateCategory={props.onCreateCategory}
        category={deleteTarget}
        childCount={selectedNode?.children.length ?? 0}
        materialCount={selectedNode?.count ?? 0}
        onDeleteCategory={props.onDeleteCategory}
      />
    </aside>
  )
}
