/**
 * 原片剪辑接口。单独一个文件是为了不和 api/client.ts 抢改动（一期/三期都在动它）。
 */

import type { ClipSaveRequest, ClipSaveResponse } from './typesClips'
import { request } from './http'

/** 剪辑结果全量写回：切点 + 磁吸重排后的片段表 + 字幕重排。 */
export function saveClips(
  projectId: string,
  body: ClipSaveRequest,
): Promise<ClipSaveResponse> {
  return request<ClipSaveResponse>(`/projects/${encodeURIComponent(projectId)}/clips`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}
