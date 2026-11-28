/** 分镜方案兜底接口。从 client.ts 拆出来只为行数（AGENTS §2.2）。 */

import type { MatchPlan } from './types'
import { request } from './http'

/** 最近一次配好的方案（后端磁盘快照）。没分析过给 404；编辑器拿它当本地方案的兜底。 */
export function getProjectPlan(projectId: string): Promise<{ job_id: string; plan: MatchPlan }> {
  return request<{ job_id: string; plan: MatchPlan }>(
    `/projects/${encodeURIComponent(projectId)}/plan`)
}
