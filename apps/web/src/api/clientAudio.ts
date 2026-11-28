/**
 * 音乐库接口：列音频、试听地址、上传（复用暂存确认那条路）。
 * 单独成文件是因为 api/client.ts 已经贴到行数上限（AGENTS §2.2）。
 */

import { ApiError, request } from './http'
import { confirmStagedMaterials, stageMaterial } from './clientStaging'
import { encodeAssetId } from './mediaUrls'
import type { AudioLibraryResponse, AudioWaveform } from './typesAudio'

/** 必须传工程帧率：后端按它算 duration_frames，不传会按 30 算错。 */
export function listAudioLibrary(
  fps: string,
  category: 'music' | 'sfx',
): Promise<AudioLibraryResponse> {
  const query = new URLSearchParams({ fps, category })
  return request<AudioLibraryResponse>(`/audio?${query.toString()}`)
}

/** 时间轴音轨只存 asset_id，试听地址在预览/混音这里拼。 */
export function audioAssetUrl(assetId: string): string {
  return `/api/audio/${encodeAssetId(assetId)}/file`
}

/** 音乐库音频的波形（和 media 那条同结构）。bins 后端只收 200~2000。 */
export function fetchAudioWaveform(assetId: string, bins: number): Promise<AudioWaveform> {
  const query = new URLSearchParams({ bins: String(bins) })
  return request<AudioWaveform>(`/audio/${encodeAssetId(assetId)}/waveform?${query}`)
}

/** 上传一条音频：先暂存（后端只探时长），再确认进 library/音乐库/{音乐,音效}/。 */
export async function uploadAudioFile(
  file: File,
  category: '音乐' | '音效',
  onProgress?: (loaded: number, total: number) => void,
): Promise<void> {
  const staged = await stageMaterial({ project: '音乐库', file, onProgress })
  const result = await confirmStagedMaterials({
    project: '音乐库',
    items: [{ staging_id: staged.staging_id, category }],
  })
  const failed = result.failed[0]
  if (failed) throw new ApiError(failed.reason, 422)
}
