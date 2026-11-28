/** 订阅后台分析任务：页面切走/回来都拿同一份状态。 */

import { useSyncExternalStore } from 'react'
import {
  analysisOf,
  analysisSnapshot,
  subscribeAnalysis,
  type TrackedAnalysis,
} from '../lib/analysisTracker'

export function useAnalysisJobs(): TrackedAnalysis[] {
  return useSyncExternalStore(subscribeAnalysis, analysisSnapshot, analysisSnapshot)
}

export function useAnalysisJob(projectId: string): TrackedAnalysis | undefined {
  useAnalysisJobs()
  return analysisOf(projectId)
}
