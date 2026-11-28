/** 素材库的整理操作：删分类、把素材挪到别的分类。
 *
 * 单独一个文件：client.ts 已经到行数上限（AGENTS §2.2）。
 */

import { request } from './http'
import type { MaterialItem } from './types'

export interface CategoryDeleted {
  project: string
  category: string
  /** 跟着进了回收站的素材条数 */
  trashed: number
}

export interface MoveResult {
  moved: MaterialItem[]
  failed: { asset_id: string; reason: string }[]
}

/** 删分类：里面的素材先全进回收站（能救回来），再删分类本身。 */
export function deleteCategory(project: string, name: string): Promise<CategoryDeleted> {
  const query = new URLSearchParams({ project, name })
  return request<CategoryDeleted>(`/catalog/categories?${query.toString()}`, {
    method: 'DELETE',
  })
}

/** 把素材挪到另一个分类。文件在库里实际换目录，素材 id 会跟着变。 */
export function moveMaterials(args: {
  assetIds: string[]
  project: string
  category: string
}): Promise<MoveResult> {
  return request<MoveResult>('/materials/move', {
    method: 'POST',
    body: JSON.stringify({ asset_ids: args.assetIds, project: args.project, category: args.category }),
  })
}
