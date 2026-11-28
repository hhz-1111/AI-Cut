/** 浏览器本地存取：把"这次分析出来的方案"存在 localStorage。
 *
 * 以前用 sessionStorage：Edge 的 --app 窗口一关，会话存储就没了，
 * 分析跑完了再打开也当成没分析过（用户 2026-11-06 反馈的问题）。
 * localStorage 按浏览器持久，关窗、重开都还在；TTL 仍由调用方控制（6 小时）。
 */

import type { MatchPlan } from '../api/types'

/** 分析结果的结构版本。切分/字段一改，旧的本地方案就不能再用了。 */
const PLAN_VERSION = 'v3'

export interface StoredPlan {
  jobId: string
  plan: MatchPlan
  savedAt: string
}

function planKey(projectId: string): string {
  return `cut.plan.${PLAN_VERSION}.${projectId}`
}

export function savePlan(projectId: string, value: { jobId: string; plan: MatchPlan }): void {
  const stored: StoredPlan = { ...value, savedAt: new Date().toISOString() }
  try {
    localStorage.setItem(planKey(projectId), JSON.stringify(stored))
  } catch {
    // 配额满了就退回会话存储：至少这次会话还能用，别把分析结果整个丢掉
    sessionStorage.setItem(planKey(projectId), JSON.stringify(stored))
  }
}

export function loadPlan(projectId: string): StoredPlan | null {
  const text = localStorage.getItem(planKey(projectId))
    ?? sessionStorage.getItem(planKey(projectId))
  if (!text) return null
  try {
    const parsed = JSON.parse(text) as StoredPlan
    if (!parsed.jobId || !parsed.plan?.segments) return null
    return parsed
  } catch {
    localStorage.removeItem(planKey(projectId))
    sessionStorage.removeItem(planKey(projectId))
    return null
  }
}

export function clearPlan(projectId: string): void {
  localStorage.removeItem(planKey(projectId))
  sessionStorage.removeItem(planKey(projectId))
}
