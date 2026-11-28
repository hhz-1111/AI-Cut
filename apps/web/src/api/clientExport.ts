/** 出片 + 导出设置接口。从 client.ts 拆出来只为行数（AGENTS §2.2）。 */

import type {
  ApplyPlanResult,
  ExportCheckBody,
  ExportCheckResult,
  ExportOptions,
  ExportRenderBody,
  PickFolderResult,
  RenderResult,
} from './types'
import { request } from './http'

/** 一键出片 job：写方案 → 重建字幕 → 渲染，前端轮询 /jobs/{id} 看进度。 */
export interface ExportJobResult {
  apply: ApplyPlanResult
  rebuild: { version: number; lines: unknown[]; warnings: string[] }
  render: RenderResult
}

export interface ExportJobBody extends ExportRenderBody {
  /** 要套用的配镜任务 id；空 = 用后端最近一次的方案快照 */
  job_id?: string
  /** 默认 true。手动导出弹窗传 false：时间轴/字幕已经编辑好，只渲染 */
  apply_plan?: boolean
  /** 默认 true。手动导出弹窗传 false：不重建字幕 */
  rebuild_subtitles?: boolean
}

export function startExportJob(
  projectId: string,
  body: ExportJobBody,
): Promise<{ job_id: string; status: string }> {
  return request<{ job_id: string; status: string }>(
    `/projects/${encodeURIComponent(projectId)}/export-job`,
    { method: 'POST', body: JSON.stringify(body) },
  )
}

/** 出片。不传 body 是老行为（不加角标）；带 body 时文件名/文件夹/角标一起生效。 */
export function renderProject(
  projectId: string,
  body?: ExportRenderBody,
): Promise<RenderResult> {
  return request<RenderResult>(`/projects/${encodeURIComponent(projectId)}/render`, {
    method: 'POST',
    ...(body ? { body: JSON.stringify(body) } : {}),
  })
}

export interface RenderSegmentBody {
  start_frame: number
  end_frame: number
  /** 工程版本；给了后端会校验，避免拿旧时间轴渲片段 */
  version?: number
}

/** 只渲一段：给编辑器“选中段预渲”用，复用后端版本化缓存。 */
export function renderSegment(
  projectId: string,
  body: RenderSegmentBody,
): Promise<RenderResult> {
  return request<RenderResult>(
    `/projects/${encodeURIComponent(projectId)}/render/segment`,
    { method: 'POST', body: JSON.stringify(body) },
  )
}

/** 片段文件地址（后端渲完才有；没渲过返回 404）。 */
export function segmentFileUrl(projectId: string, startFrame: number,
                               endFrame: number): string {
  const query = new URLSearchParams({
    start_frame: String(startFrame), end_frame: String(endFrame),
  })
  return `/api/projects/${encodeURIComponent(projectId)}/render/segment/file?${query}`
}

/** 导出弹窗要的默认值：默认文件夹/文件名、角标图、上次设置。 */
export function getExportOptions(projectId: string): Promise<ExportOptions> {
  return request<ExportOptions>(`/projects/${encodeURIComponent(projectId)}/export/options`)
}

/** 导出前预检：字幕会不会压住警示语、有没有别的拦路问题。 */
export function checkExport(projectId: string, body: ExportCheckBody): Promise<ExportCheckResult> {
  return request<ExportCheckResult>(`/projects/${encodeURIComponent(projectId)}/export/check`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

/** 角标 PNG 的地址（key=logo|warning_tencent|warning_bytedance）。options 没给 preview_url 时兜底。 */
export function exportOverlayUrl(key: string): string {
  return `/api/export/overlay/${encodeURIComponent(key)}`
}

export interface FolderItem {
  name: string
  path: string
}

export interface FolderListing {
  path: string
  parent: string | null
  /** path 为空时给"盘符 + 桌面/下载/文档"入口 */
  roots: FolderItem[]
  items: FolderItem[]
}

/** 导出弹窗里自己画的文件夹浏览器（中文、在页面最上层，不弹系统对话框）。 */
export function listFolders(path = ''): Promise<FolderListing> {
  const query = new URLSearchParams()
  if (path) query.set('path', path)
  return request<FolderListing>(`/export/folders?${query.toString()}`)
}

/**
 * 弹本机的文件夹选择框（后端代劳：浏览器拿不到本机绝对路径）。
 * 用户取消返回 {cancelled:true}；这台机器弹不出来会 503，前端提示改手填。
 */
export function pickExportFolder(): Promise<PickFolderResult> {
  return request<PickFolderResult>('/export/pick-folder', {
    method: 'POST',
    body: JSON.stringify({}),
  })
}
