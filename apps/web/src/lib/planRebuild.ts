/** 套完分镜方案顺手重建字幕；接口不可用/没读到文案就降级，不影响已经套用的空镜。 */

import { ApiError } from '../api/client'
import { rebuildProjectSubtitles, type RebuildSubtitlesResult } from '../api/clientSubtitles'

export async function rebuildAfterApply(
  projectId: string,
  version: number,
): Promise<RebuildSubtitlesResult | null> {
  try {
    return await rebuildProjectSubtitles(projectId, version)
  } catch (exc) {
    if (exc instanceof ApiError && [404, 405, 422].includes(exc.status)) return null
    throw exc
  }
}
