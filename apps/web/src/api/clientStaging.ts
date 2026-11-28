/** 上传预识别（暂存）接口。
 *
 * 流程：选文件 → `stageMaterial` 逐条暂存（后端抽首帧 + AI 认分类）
 *      → 人可以在界面上改分类 → `confirmStagedMaterials` 才真正进素材库。
 * 单独一个文件：client.ts 已到行数上限（AGENTS §2.2）。
 */

import { request } from './http'
import { uploadJson } from './client'
import type { StageConfirmBody, StageConfirmResult, StagedMaterial } from './typesStaging'

/** 暂存一条文件，顺手拿回它的首帧和 AI 的分类建议。 */
export function stageMaterial(args: {
  project: string
  file: File
  onProgress?: (loaded: number, total: number) => void
}): Promise<StagedMaterial> {
  const form = new FormData()
  form.set('project', args.project)
  form.set('file', args.file)
  return uploadJson<StagedMaterial>({
    path: '/staging/materials',
    form,
    onProgress: args.onProgress,
  })
}

/** 确认上传：按人改过的分类搬进素材库。 */
export function confirmStagedMaterials(body: StageConfirmBody): Promise<StageConfirmResult> {
  return request<StageConfirmResult>('/staging/materials/confirm', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

/** 撤掉一条待确认的（文件一起删，没进过素材库）。 */
export function dropStagedMaterial(stagingId: string): Promise<{ dropped: string }> {
  return request<{ dropped: string }>(
    `/staging/materials/${encodeURIComponent(stagingId)}`,
    { method: 'DELETE' },
  )
}

/** 待确认清单：刷新页面之后还能接着确认。 */
export function listStagedMaterials(project: string): Promise<StagedMaterial[]> {
  const query = new URLSearchParams({ project })
  return request<StagedMaterial[]>(`/staging/materials?${query.toString()}`)
}
