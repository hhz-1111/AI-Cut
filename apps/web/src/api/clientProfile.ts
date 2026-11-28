/** 读懂素材：上传后在后台读画面，前端轮询状态。
 *
 * 单独一个文件：client.ts 已经到行数上限（AGENTS §2.2）。
 * 后端接口见 api/material_profile.py 和 api/routes_assets.py。
 */

import { request } from './http'
import { encodeAssetId } from './mediaUrls'

/** running = 正在调模型；done = 有画像；failed = 这轮没读成；idle = 还没读过 */
export type ProfileStateName = 'idle' | 'running' | 'done' | 'failed'

export interface ProfileState {
  state: ProfileStateName
  error: string
}

/** 查一批素材的读懂状态（上传弹窗一次问全部行，别一条一个请求）。 */
export function profileStatus(assetIds: string[]): Promise<Record<string, ProfileState>> {
  const query = new URLSearchParams()
  for (const assetId of assetIds) query.append('asset_ids', assetId)
  return request<Record<string, ProfileState>>(`/materials/profile-status?${query.toString()}`)
}

/** 手动让 AI 重读一条素材。自动读失败时的兜底入口。 */
export function profileMaterial(assetId: string): Promise<{ queued: boolean }> {
  return request<{ queued: boolean }>(`/materials/${encodeAssetId(assetId)}/profile`, {
    method: 'POST',
  })
}
