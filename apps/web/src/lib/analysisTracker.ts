/** 分析任务的"后台线程"：页面切走、窗口关掉，任务照样跑；回来接着看进度。
 *
 * 为什么放模块级单例：以前 MatchRunner 自己提交 + 轮询，组件一卸载就丢了 job_id，
 * 再打开分析页又提交一遍 → 新任务排在旧任务后面，界面看着永远 0%（用户 2026-11-06 反馈）。
 * 现在 job_id 存在模块里 + localStorage，页面只订阅这里的状态：
 *   · 切到别的页面：轮询不停，右下角气泡继续报进度；
 *   · 关掉窗口再打开：从 localStorage 接回同一个 job；
 *   · 任务跑完：方案落盘（localStorage），气泡提示完成，点小窗进编辑页。
 */

import { getJob, submitMatch } from '../api/client'
import { ApiError } from '../api/http'
import type { JobState, MatchPlan } from '../api/types'
import { sleep } from './async'
import { describeError } from './errors'
import { savePlan } from './storage'

export type TrackedStatus = 'running' | 'done' | 'failed'

export interface TrackedAnalysis {
  projectId: string
  jobId: string
  status: TrackedStatus
  progress: number
  message: string
  error: string
  result: MatchPlan | null
  title: string
  /** 这次分析开始的时间戳（毫秒）：切页/从气泡回来，已用时长要接着走，不能从 0 重算。 */
  startedAt: number
  updatedAt: number
  /** 完成/失败气泡被用户点掉了 */
  dismissed: boolean
}

export interface AnalysisOptions {
  title?: string
  /** 认不出项目时人工指定，会带到配镜接口上 */
  forcedProject?: string
}

interface StoredJob {
  jobId: string
  title: string
  startedAt: number
  /** 认不出项目时人工指定的项目，服务重启后重投要带上 */
  forcedProject?: string
  /** 分析已经失败：刷新只恢复失败页，绝不再自动提交（重跑要用户自己点）。 */
  status?: 'failed'
  error?: string
}

const STORAGE_PREFIX = 'cut.analysis.v1.'
const POLL_MS = 1200
/** 连续这么多次网络错误才判失败：断网两秒不该把一条跑了一半的分析废掉。 */
const MAX_NETWORK_RETRIES = 15
/** 关窗口超过 6 小时的任务不再接：方案本身也只保 6 小时。 */
const MAX_AGE_MS = 6 * 60 * 60 * 1000

const jobs = new Map<string, TrackedAnalysis>()
const generations = new Map<string, number>()
const forcedProjects = new Map<string, string>()
const polling = new Set<string>()
/** 服务的任务丢了（重启过）又没磁盘方案时，等这一轮轮询收尾再重新提交 */
const restartQueue = new Set<string>()
const listeners = new Set<() => void>()
let snapshot: TrackedAnalysis[] = []

function refresh(): void {
  snapshot = [...jobs.values()].sort((left, right) => right.updatedAt - left.updatedAt)
  for (const listener of listeners) listener()
}

export function subscribeAnalysis(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function analysisSnapshot(): TrackedAnalysis[] {
  return snapshot
}

/** 还在跑/排队中的任务。排队中按约定仍记 running，这里非终态一律算活跃。 */
export function activeAnalyses(): TrackedAnalysis[] {
  return snapshot.filter((job) => job.status !== 'done' && job.status !== 'failed')
}

/** 活跃分析任务数：上传入口用它做「同时最多 5 条」的前端拦截。 */
export function activeAnalysisCount(): number {
  return activeAnalyses().length
}

export function analysisOf(projectId: string): TrackedAnalysis | undefined {
  return jobs.get(projectId)
}

function put(state: TrackedAnalysis): void {
  jobs.set(state.projectId, state)
  refresh()
}

function generation(projectId: string): number {
  return generations.get(projectId) ?? 0
}

function bump(projectId: string): number {
  const next = generation(projectId) + 1
  generations.set(projectId, next)
  return next
}

function startRecord(projectId: string, jobId: string, title: string, message: string,
                     startedAt = Date.now()): void {
  put({
    projectId, jobId, status: 'running', progress: 0, message, error: '',
    result: null, title, startedAt, updatedAt: Date.now(), dismissed: false,
  })
}

function persist(projectId: string, record: StoredJob | null): void {
  try {
    if (record) localStorage.setItem(STORAGE_PREFIX + projectId, JSON.stringify(record))
    else localStorage.removeItem(STORAGE_PREFIX + projectId)
  } catch {
    // 存储不可用就当没有后台恢复：本次会话内的轮询照常
  }
}

function persisted(projectId: string): StoredJob | null {
  try {
    const text = localStorage.getItem(STORAGE_PREFIX + projectId)
    if (!text) return null
    const record = JSON.parse(text) as StoredJob
    const stale = Date.now() - Number(record.startedAt || 0) > MAX_AGE_MS
    // 失败记录没有 job_id（提交就失败时），但它必须留下来挡住刷新后的自动重投。
    if (stale || (!record.jobId && record.status !== 'failed')) {
      persist(projectId, null)
      return null
    }
    return record
  } catch {
    persist(projectId, null)
    return null
  }
}

function succeed(projectId: string, jobId: string, plan: MatchPlan, gen: number): void {
  if (generation(projectId) !== gen) return
  const prev = jobs.get(projectId)
  try {
    savePlan(projectId, { jobId, plan })
  } catch {
    // 本地方案写不进去（配额满/隐私模式）也别让任务停在 running：结果还在后端磁盘快照里
  }
  persist(projectId, null)
  forcedProjects.delete(projectId)
  put({
    projectId, jobId, status: 'done', progress: 100, message: '分析完成', error: '',
    result: plan, title: prev?.title ?? '', startedAt: prev?.startedAt ?? Date.now(),
    updatedAt: Date.now(), dismissed: false,
  })
}

function fail(projectId: string, gen: number, message: string): void {
  if (generation(projectId) !== gen) return
  const prev = jobs.get(projectId)
  const stored: StoredJob = {
    jobId: prev?.jobId ?? '', title: prev?.title ?? '',
    startedAt: prev?.startedAt ?? Date.now(),
    forcedProject: forcedProjects.get(projectId) || undefined,
    status: 'failed', error: message,
  }
  persist(projectId, stored)
  putFailed(projectId, stored, message)
}

/** 把失败状态放进内存（刷新恢复失败记录、任务失败都走这里）。 */
function putFailed(projectId: string, stored: StoredJob, message: string): void {
  put({
    projectId, jobId: stored.jobId, status: 'failed', progress: 0,
    message, error: message, result: null, title: stored.title,
    startedAt: stored.startedAt, updatedAt: Date.now(), dismissed: false,
  })
}

/** 服务重启把任务弄丢了（GET /jobs 404）：等这一轮轮询收尾，重新提交。
 *
 * 不拿磁盘上的旧方案冒充"这次分析完成"——重新提交同一条片子会命中整条计划缓存，
 * 通常几秒就回来，而且拿到的一定是对应这次请求的方案。
 */
function queueRestart(projectId: string, gen: number): void {
  if (generation(projectId) === gen) restartQueue.add(projectId)
}

function finishFromJob(projectId: string, jobId: string, job: JobState, gen: number): void {
  if (job.status === 'done' && job.result) {
    succeed(projectId, jobId, job.result, gen)
    return
  }
  fail(projectId, gen, job.status === 'done'
    ? '分析跑完了但没拿到方案，重新分析一次试试'
    : job.error || '分析没有成功，请重新试一次')
}

/** 查一次任务状态；返回 false 表示该停下来了（终态/被新任务顶掉）。 */
async function pollOnce(
  projectId: string, jobId: string, gen: number, failures: number,
): Promise<number> {
  let job: JobState
  try {
    job = await getJob(jobId)
  } catch (exc) {
    if (exc instanceof ApiError && exc.status === 404) {
      queueRestart(projectId, gen)
      return -1
    }
    const next = failures + 1
    if (next >= MAX_NETWORK_RETRIES) fail(projectId, gen, describeError(exc))
    return next >= MAX_NETWORK_RETRIES ? -1 : next
  }
  if (generation(projectId) !== gen) return -1
  const prev = jobs.get(projectId)
  if (!prev || prev.jobId !== jobId) return -1
  // 只有 done/failed 是终态。后端排队位次按约定仍走 running（message 写“排队中…”）；
  // 万一以后真加了新的非终态（比如 queued），也一并在跑，别误判成失败。
  if (job.status !== 'done' && job.status !== 'failed') {
    put({
      ...prev, status: 'running',
      progress: Math.max(prev.progress, Number(job.progress) || 0),
      message: job.message || prev.message, updatedAt: Date.now(),
    })
    return 0
  }
  finishFromJob(projectId, jobId, job, gen)
  return -1
}

async function poll(projectId: string, jobId: string, gen: number): Promise<void> {
  const key = `${projectId}:${jobId}`
  if (polling.has(key)) return
  polling.add(key)
  let failures = 0
  try {
    while (generation(projectId) === gen) {
      failures = await pollOnce(projectId, jobId, gen, failures)
      if (failures < 0) return
      await sleep(POLL_MS)
    }
  } finally {
    polling.delete(key)
    if (restartQueue.delete(projectId)) startFresh(projectId)
  }
}

async function submit(
  projectId: string, forcedProject: string, title: string, gen: number,
): Promise<void> {
  try {
    const job = await submitMatch(projectId, forcedProject)
    if (generation(projectId) !== gen) return
    const startedAt = Date.now()
    put({
      projectId, jobId: job.job_id, status: 'running', progress: 0,
      message: '正在提交分析任务…', error: '', result: null, title,
      startedAt, updatedAt: startedAt, dismissed: false,
    })
    persist(projectId, {
      jobId: job.job_id, title, startedAt,
      forcedProject: forcedProject || undefined,
    })
    void poll(projectId, job.job_id, gen)
  } catch (exc) {
    if (generation(projectId) !== gen) return
    fail(projectId, gen, describeError(exc))
  }
}

/** 服务重启把任务弄丢了、又没有磁盘方案：重新提交一次（有缓存的话几秒就回来）。 */
function startFresh(projectId: string): void {
  const title = jobs.get(projectId)?.title ?? ''
  const forcedProject = forcedProjects.get(projectId) ?? ''
  const gen = bump(projectId)
  startRecord(projectId, '', title, '服务重启过，重新提交分析…')
  void submit(projectId, forcedProject, title, gen)
}

/** 页面打开时接上没跑完的任务；已经有任务在跑就什么都不做。 */
export function ensureAnalysis(projectId: string, options: AnalysisOptions = {}): void {
  if (jobs.get(projectId)?.status === 'running') return
  const gen = bump(projectId)
  const stored = persisted(projectId)
  const title = options.title || stored?.title || jobs.get(projectId)?.title || ''
  const forcedProject = options.forcedProject || stored?.forcedProject || ''
  forcedProjects.set(projectId, forcedProject)
  if (stored?.status === 'failed') {
    putFailed(projectId, stored, stored.error || '上次分析没跑成，重新分析一次试试')
    return
  }
  if (stored?.jobId) {
    startRecord(projectId, stored.jobId, title, '正在恢复分析进度…', stored.startedAt)
    void poll(projectId, stored.jobId, gen)
    return
  }
  startRecord(projectId, '', title, '正在提交分析任务…')
  void submit(projectId, forcedProject, title, gen)
}

/** 用户主动点「重新分析/换项目重新分析」：丢掉旧任务，从头来一个。 */
export function restartAnalysis(projectId: string, options: AnalysisOptions = {}): void {
  persist(projectId, null)
  const gen = bump(projectId)
  const title = options.title ?? jobs.get(projectId)?.title ?? ''
  const forcedProject = options.forcedProject ?? ''
  forcedProjects.set(projectId, forcedProject)
  startRecord(projectId, '', title, '正在提交分析任务…')
  void submit(projectId, forcedProject, title, gen)
}

/** 打开应用时把上次没跑完（或没看结果）的分析接回来。
 *
 * 返回最近开始的那个工程 id：从托盘重新打开界面时，App 直接切到这条片子的分析页，
 * 用户看到的是还在跑的任务（进度接上）或刚跑完的二选一页，而不是停在首页。
 * 没有要接回来的任务就返回 null。
 */
export function resumePersistedAnalyses(): string | null {
  let keys: string[] = []
  try {
    keys = Object.keys(localStorage)
  } catch {
    return null
  }
  let target: string | null = null
  let targetAt = 0
  for (const key of keys) {
    if (!key.startsWith(STORAGE_PREFIX)) continue
    const projectId = key.slice(STORAGE_PREFIX.length)
    const stored = persisted(projectId)
    if (!stored) continue
    if (stored.startedAt > targetAt) {
      targetAt = stored.startedAt
      target = projectId
    }
    // 失败记录只用来把界面带回分析页看兜底页；不轮询、不重投，重跑要用户自己点。
    if (stored.status === 'failed' || jobs.has(projectId)) continue
    const gen = bump(projectId)
    startRecord(projectId, stored.jobId, stored.title, '正在恢复分析进度…',
                stored.startedAt)
    void poll(projectId, stored.jobId, gen)
  }
  return target
}

/** 点掉完成/失败气泡。正在跑的不让点掉，免得用户以为任务没了。 */
export function dismissBubble(projectId: string): void {
  const prev = jobs.get(projectId)
  if (!prev || prev.status === 'running') return
  put({ ...prev, dismissed: true, updatedAt: Date.now() })
}

/** 数字人工程不该走智能换空镜分析：清掉它残留的分析记录/气泡/本地缓存。 */
export function forgetAnalysis(projectId: string): void {
  bump(projectId)
  polling.delete(projectId)
  restartQueue.delete(projectId)
  forcedProjects.delete(projectId)
  jobs.delete(projectId)
  persist(projectId, null)
  refresh()
}
