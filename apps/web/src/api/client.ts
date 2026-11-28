/**
 * 后端接口客户端。函数名照契约 §6，调用方只认这一层。
 * 错误统一转成 ApiError，消息直接用后端给的中文，不自己编。
 */

import type {
  ApplyPlanBody,
  ApplyPlanResult,
  BrollIntervalsBody,
  CreateCategoryPayload,
  CreateCategoryResult,
  FontOption,
  ImportSrtBody,
  ImportSrtResult,
  JobState,
  LibraryOverview,
  MatchJob,
  MaterialItem,
  MaterialPage,
  MaterialQuery,
  MediaAsset,
  ProjectDetail,
  ProjectHistoryEntry,
  ProjectSummary,
  RestoreHistoryResult,
  ReflowSubtitlesBody,
  ReflowSubtitlesResult,
  SubtitleLine,
  Timeline,
  TimelineState,
  TrashedItem,
} from './types'

import { ApiError, readErrorText, request, requestText } from './http'
import { encodeAssetId, profileOfQuality, type PreviewQuality } from './mediaUrls'

// 出片/导出这几个从 clientExport 转发：行数超了（AGENTS §2.2），调用方 import 照旧
export { checkExport, exportOverlayUrl, getExportOptions, renderProject } from './clientExport'
export { getProjectPlan } from './clientPlan'
// 上传预识别（暂存）那几个接口：从 client.ts 拆出去只为行数
export { confirmStagedMaterials, dropStagedMaterial, listStagedMaterials, stageMaterial }
  from './clientStaging'
import { withQuery } from './query'

export { ApiError } from './http'
export { mediaFileUrl, mediaThumbUrl, profileOfQuality, PREVIEW_QUALITIES, PREVIEW_QUALITY_KEY }
  from './mediaUrls'
export type { PreviewQuality } from './mediaUrls'

// ============ 上传 ============

export type ProgressHandler = (loaded: number, total: number) => void

interface UploadOptions {
  path: string
  form: FormData
  onProgress?: ProgressHandler
}

export function uploadJson<T>({ path, form, onProgress }: UploadOptions): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `/api${path}`)
    xhr.upload.onprogress = (event) => {
      onProgress?.(event.loaded, event.lengthComputable ? event.total : 0)
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(JSON.parse(xhr.responseText) as T)
        return
      }
      reject(new ApiError(readErrorText(xhr.responseText, xhr.status), xhr.status))
    }
    xhr.onerror = () => reject(new ApiError('连不上后端：上传中断了', 0))
    xhr.send(form)
  })
}

export interface UploadMaterialArgs {
  project: string
  category: string
  file: File
  uploader?: string
  onProgress?: ProgressHandler
}

export function uploadSource(file: File, onProgress?: ProgressHandler): Promise<MediaAsset> {
  const form = new FormData()
  form.set('file', file)
  return uploadJson<MediaAsset>({ path: '/sources/upload', form, onProgress })
}

export function uploadMaterial(args: UploadMaterialArgs): Promise<MaterialItem> {
  const form = new FormData()
  form.set('project', args.project)
  form.set('category', args.category)
  form.set('file', args.file)
  if (args.uploader) form.set('uploader', args.uploader)
  return uploadJson<MaterialItem>({
    path: '/materials/upload',
    form,
    onProgress: args.onProgress,
  })
}

// ============ 工程 ============

export function listProjects(kind?: string): Promise<ProjectSummary[]> {
  const query = new URLSearchParams()
  if (kind) query.set('kind', kind)
  return request<ProjectSummary[]>(withQuery('/projects', query))
}

export function getProject(projectId: string): Promise<ProjectDetail> {
  return request<ProjectDetail>(`/projects/${encodeURIComponent(projectId)}`)
}

/** 最近保存的历史版本（时间轴整份快照）。 */
export function listHistory(projectId: string, limit = 20): Promise<ProjectHistoryEntry[]> {
  const query = new URLSearchParams({ limit: String(limit) })
  return request<ProjectHistoryEntry[]>(
    withQuery(`/projects/${encodeURIComponent(projectId)}/history`, query),
  )
}

/** 把某一版快照恢复成新版本（版本号只增不减）。 */
export function restoreHistory(projectId: string, version: number): Promise<RestoreHistoryResult> {
  return request<RestoreHistoryResult>(
    `/projects/${encodeURIComponent(projectId)}/history/${version}/restore`,
    { method: 'POST' },
  )
}

export function createProject(title: string, timeline: Timeline): Promise<ProjectDetail> {
  return request<ProjectDetail>('/projects', {
    method: 'POST',
    body: JSON.stringify({ title, timeline }),
  })
}

export function saveTimeline(
  projectId: string,
  timeline: Timeline,
  version: number,
): Promise<{ version: number }> {
  return request<{ version: number }>(`/projects/${encodeURIComponent(projectId)}/timeline`, {
    method: 'PATCH',
    body: JSON.stringify({ version, timeline }),
  })
}

export function deleteProject(projectId: string): Promise<void> {
  return request<void>(`/projects/${encodeURIComponent(projectId)}`, { method: 'DELETE' })
}

/** 改工程标题（首页右键重命名用）。不动时间轴、不动版本号。 */
export function renameProject(projectId: string, title: string): Promise<ProjectSummary> {
  return request<ProjectSummary>(`/projects/${encodeURIComponent(projectId)}/title`, {
    method: 'PATCH',
    body: JSON.stringify({ title }),
  })
}

/** 断句重排：后端只返回算好的行，不写时间轴。wordCuts 是每行文字的词边界。 */
export function reflowSubtitles(
  projectId: string,
  lines: SubtitleLine[],
  fps?: string,
  wordCuts?: number[][],
): Promise<ReflowSubtitlesResult> {
  const body: ReflowSubtitlesBody = { lines }
  if (fps) body.fps = fps
  if (wordCuts && wordCuts.length > 0) body.word_cuts = wordCuts
  return request<ReflowSubtitlesResult>(
    `/projects/${encodeURIComponent(projectId)}/subtitles/reflow`,
    { method: 'POST', body: JSON.stringify(body) },
  )
}

/** 导入 SRT：后端替换整份字幕，返回新版本和解析后的行。 */
export function importSrt(
  projectId: string,
  version: number,
  content: string,
): Promise<ImportSrtResult> {
  const body: ImportSrtBody = { version, content }
  return request<ImportSrtResult>(
    `/projects/${encodeURIComponent(projectId)}/subtitles/import`,
    { method: 'POST', body: JSON.stringify(body) },
  )
}

/** 导出 SRT：返回文件文本，不写时间轴。 */
export function exportSrt(projectId: string): Promise<string> {
  return requestText(`/projects/${encodeURIComponent(projectId)}/subtitles/export.srt`)
}

export function setSource(
  projectId: string,
  assetId: string,
  startFrame = 0,
): Promise<TimelineState> {
  return request<TimelineState>(`/projects/${encodeURIComponent(projectId)}/source`, {
    method: 'POST',
    body: JSON.stringify({ asset_id: assetId, start_frame: startFrame }),
  })
}

// ============ 配镜 / 出片 ============

export function submitMatch(projectId: string, project = ''): Promise<MatchJob> {
  const suffix = project ? `?project=${encodeURIComponent(project)}` : ''
  return request<MatchJob>(`/projects/${encodeURIComponent(projectId)}/match${suffix}`, {
    method: 'POST',
  })
}

export function getJob(jobId: string): Promise<JobState> {
  return request<JobState>(`/jobs/${encodeURIComponent(jobId)}`)
}

export function applyPlan(projectId: string, body: ApplyPlanBody): Promise<ApplyPlanResult> {
  return request<ApplyPlanResult>(`/projects/${encodeURIComponent(projectId)}/apply-plan`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function saveBrollIntervals(
  projectId: string,
  body: BrollIntervalsBody,
): Promise<ApplyPlanResult> {
  return request<ApplyPlanResult>(`/projects/${encodeURIComponent(projectId)}/broll-intervals`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

/** 成片地址。直接丢给 <video src>，别 fetch 成 blob。 */
export function outputUrl(projectId: string): string {
  return `/api/projects/${encodeURIComponent(projectId)}/output`
}

// ============ 素材库 ============

export function listLibrary(): Promise<LibraryOverview> {
  return request<LibraryOverview>('/library')
}

export function listLibraryMaterials(params: MaterialQuery = {}): Promise<MaterialPage> {
  const query = new URLSearchParams()
  const addText = (key: string, value?: string) => {
    if (value) query.set(key, value)
  }
  addText('project', params.project)
  addText('category', params.category)
  addText('q', params.q)
  addText('tag', params.tag)
  addText('uploader', params.uploader)
  addText('exclude', params.exclude)
  addText('sort', params.sort)
  if (params.min_frames) query.set('min_frames', String(params.min_frames))
  if (params.limit) query.set('limit', String(params.limit))
  if (params.offset) query.set('offset', String(params.offset))
  if (params.unused) query.set('unused', 'true')
  // false 是有效筛选（只看未画像），不能被真值判断吞掉
  if (params.profiled !== undefined) query.set('profiled', String(params.profiled))
  return request<MaterialPage>(withQuery('/library/materials', query))
}

/** 单条素材元数据（重选时段弹窗要知道素材自己的 fps / 总帧数 / 版本，不拿工程 fps 猜）。 */
export function getMaterialMeta(assetId: string): Promise<MaterialItem> {
  const query = new URLSearchParams({ asset_id: assetId })
  return request<MaterialItem>(withQuery('/library/materials/meta', query))
}

/** 素材版本：asset_id -> 内容哈希。缩略图 URL 用它做 `?v=`，换文件后不会显示旧图。 */
export function getMediaVersions(assetIds: string[]): Promise<Record<string, string>> {
  const query = new URLSearchParams()
  for (const assetId of assetIds) query.append('asset_ids', assetId)
  return request<Record<string, string>>(withQuery('/media/versions', query))
}

/** 项目打开/切画质后后台预热当前档位代理；失败不影响正常预览。 */
export function prewarmProjectProxies(
  projectId: string, quality: PreviewQuality = 540,
): Promise<{ queued: number }> {
  const query = new URLSearchParams({ profile: profileOfQuality(quality) })
  return request<{ queued: number }>(
    withQuery(`/projects/${encodeURIComponent(projectId)}/proxy/prewarm`, query),
    { method: 'POST' },
  )
}

export function trashMaterial(assetId: string): Promise<{ trashed: string }> {
  return request<{ trashed: string }>(`/materials/${encodeAssetId(assetId)}`, {
    method: 'DELETE',
  })
}

export function listTrash(): Promise<{ items: TrashedItem[] }> {
  return request<{ items: TrashedItem[] }>('/library/trash')
}

export function restoreTrash(trashId: string): Promise<{ restored: string }> {
  return request<{ restored: string }>(
    `/library/trash/${encodeURIComponent(trashId)}/restore`,
    { method: 'POST' },
  )
}

export function createCategory(payload: CreateCategoryPayload): Promise<CreateCategoryResult> {
  return request<CreateCategoryResult>('/catalog/categories', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function profileMaterials(): Promise<MatchJob> {
  return request<MatchJob>('/materials/profile', { method: 'POST' })
}

/** 字幕可选字体（契约 §2.11）。 */
export function listFonts(): Promise<FontOption[]> {
  return request<FontOption[]>('/fonts')
}

/** 字体文件的 web URL，给预览用的 FontFace 加载。 */
export function fontFileUrl(label: string): string {
  return withQuery('/api/fonts/file', new URLSearchParams({ label }))
}

/** 兼容旧调用名，等同 listFonts。 */
export const fetchFonts = listFonts

// ============ 时间轴音频波形 ============

/** [最小值, 最大值]，归一化到 -1..1；一条对应一个时间桶。 */
export type WaveformPeaks = Array<[number, number]>

export interface WaveformResult {
  peaks: WaveformPeaks
  bins: number
  duration_sec: number
}

/** 音频轨波形 peaks。bins 越大越细，前端按画布宽度取。 */
export function fetchWaveform(assetId: string, bins: number): Promise<WaveformResult> {
  return request<WaveformResult>(`/media/${encodeAssetId(assetId)}/waveform?bins=${bins}`)
}
