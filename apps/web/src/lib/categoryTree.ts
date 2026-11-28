/** 分类路径纯函数：父/叶/子判断、扁平或嵌套分类 → 两层树、树 → 可选项。 */

export interface CategoryLike {
  /** 分类路径，如「利益点/腰腹」；老数据是扁平名。 */
  name: string
  short?: string
  count?: number
  unprofiled?: number
  children?: CategoryLike[]
}

export interface CategoryNode {
  /** 完整路径 */
  name: string
  short: string
  count: number
  unprofiled: number
  children: CategoryNode[]
}

/** 「利益点/腰腹」→「利益点」；没有父级返回空串。 */
export function parentOf(path: string): string {
  const cut = path.lastIndexOf('/')
  return cut > 0 ? path.slice(0, cut) : ''
}

/** 「利益点/腰腹」→「腰腹」；扁平名原样返回。 */
export function leafOf(path: string): string {
  const cut = path.lastIndexOf('/')
  return cut >= 0 ? path.slice(cut + 1) : path
}

/** path 是不是 parent 的直接或更深子级。 */
export function isChildOf(path: string, parent: string): boolean {
  return parent !== '' && path.startsWith(`${parent}/`)
}

/** 拼出完整路径；空父/空叶都兜住。 */
export function joinPath(parent: string, leaf: string): string {
  if (!parent) return leaf
  if (!leaf) return parent
  return `${parent}/${leaf}`
}

/** 父级显示用：自己的直属计数 + 所有子级计数。 */
function totalize(node: CategoryNode): CategoryNode {
  const children = node.children.map(totalize)
  const childCount = children.reduce((sum, item) => sum + item.count, 0)
  const childUnprofiled = children.reduce((sum, item) => sum + item.unprofiled, 0)
  return {
    ...node, children,
    count: node.count + childCount,
    unprofiled: node.unprofiled + childUnprofiled,
  }
}

function nodeOf(item: CategoryLike, path: string): CategoryNode {
  return {
    name: path,
    short: item.short || leafOf(path),
    count: item.count ?? 0,
    unprofiled: item.unprofiled ?? 0,
    children: (item.children ?? []).map((child) => childNodeOf(child, path)),
  }
}

/** 嵌套分类的子级要补全父路径（后端嵌套时子级可能只给叶子名）。 */
function childNodeOf(item: CategoryLike, parent: string): CategoryNode {
  const path = item.name.includes('/') ? item.name : joinPath(parent, item.name)
  return nodeOf(item, path)
}

/** 扁平的「父/子」分类按父分组；老数据（扁平名）每个都当根。 */
function groupFlat(categories: CategoryLike[]): CategoryNode[] {
  const roots = new Map<string, CategoryNode>()
  const children = new Map<string, CategoryNode[]>()
  for (const item of categories) {
    const parent = parentOf(item.name)
    if (!parent) {
      roots.set(item.name, nodeOf(item, item.name))
      continue
    }
    const rows = children.get(parent) ?? []
    rows.push({ ...nodeOf(item, item.name), children: [] })
    children.set(parent, rows)
  }
  for (const [parent, rows] of children) {
    const root = roots.get(parent) ?? { name: parent, short: parent, count: 0, unprofiled: 0, children: [] }
    root.children = rows
    roots.set(parent, root)
  }
  return [...roots.values()].map(totalize)
}

/**
 * 分类 → 两层树。
 * - 后端给嵌套 children（P4 后）就按嵌套展开；
 * - 老数据/扁平路径列表就按 parentOf 分组，父级计数=直属+子级。
 */
export function groupByParent(categories: CategoryLike[]): CategoryNode[] {
  const nested = categories.some((item) => (item.children?.length ?? 0) > 0)
  if (!nested) return groupFlat(categories)
  return categories.map((item) => totalize(nodeOf(item, item.name)))
}

/** 树 → 下拉可选项（父在前、子在后，带完整路径）。 */
export function flattenCategories(categories: CategoryLike[]): Array<{ name: string; depth: number }> {
  const rows: Array<{ name: string; depth: number }> = []
  for (const node of groupByParent(categories)) {
    rows.push({ name: node.name, depth: 0 })
    for (const child of node.children) rows.push({ name: child.name, depth: 1 })
  }
  return rows
}
