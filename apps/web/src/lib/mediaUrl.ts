/**
 * 媒体/缩略图 URL 的唯一出口。
 *
 * 为什么要收口：同一资源必须永远拼出同一个 URL（同样的参数顺序 + 同样的版本参数），
 * 否则浏览器会当成两份资源，同一帧/同一张图被请求两遍；版本参数（内容哈希或 mtime 哈希）
 * 也得统一进来，不然换文件后可能拿旧图。组件里别再手拼 `/api/media/...`。
 *
 * 版本参数是**可选**的：没有版本时保持旧 URL（后端契约不变，旧链接照样能开）。
 */

import { withQuery } from '../api/query'

/** 预览画质三档（用户 2026-11-13 点名）：540 流畅 / 720 清晰 / 1080 原画质。 */
export type PreviewQuality = 540 | 720 | 1080

export const PREVIEW_QUALITIES: PreviewQuality[] = [540, 720, 1080]

export const PREVIEW_QUALITY_KEY = 'previewQuality'

/** 画质 → 视频代理 profile；1080p 档是「原画质」，后端按源文件能否直通处理。 */
export function profileOfQuality(quality: PreviewQuality): '540p' | '720p' | '1080p' {
  return `${quality}p`
}

/** 版本值统一成字符串；空串 = 没有版本（不硬造，保持旧 URL）。 */
export function versionToken(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return ''
  return String(value).trim()
}

/** 从 `asset_id -> 版本` 的表里取版本（表可能还没加载完，取不到就空串）。 */
export function versionOf(versions: Record<string, string> | null | undefined,
                          assetId: string): string {
  if (!versions) return ''
  return versionToken(versions[assetId])
}

/** asset_id 带斜杠，按路径段逐段编码，别把斜杠也编了。
 *  括号必须也编码：CSS 的 url(...) 里裸括号会把声明整条废掉（缩略图就是背景图）。 */
export function encodeAssetId(assetId: string): string {
  return assetId.split('/').map(encodePathPart).join('/')
}

function encodePathPart(part: string): string {
  return encodeURIComponent(part).replace(/[()']/g, (char) =>
    `%${char.charCodeAt(0).toString(16).toUpperCase()}`)
}

/**
 * 抽帧时间统一保留 3 位小数：同一帧在不同渲染路径里算出来的秒数可能差最后一两位
 * 浮点尾数，那会被浏览器当成两个 URL——同一张缩略图就被请求两遍。
 */
const THUMB_SEC_DECIMALS = 3

function thumbSec(value: number): string {
  return String(Number(value.toFixed(THUMB_SEC_DECIMALS)))
}

/** 素材文件 URL。`version` 可选：给了就带 `?v=`，换文件后浏览器不会拿旧视频。 */
export function mediaFileUrl(assetId: string, profile?: string,
                             version?: string | number): string {
  const query = new URLSearchParams()
  // 编辑器按当前预览档位传 540p/720p/1080p；不传仍读原文件（素材详情、下载等）。
  if (profile) query.set('profile', profile)
  const token = versionToken(version)
  if (token) query.set('v', token)
  return withQuery(`/api/media/${encodeAssetId(assetId)}/file`, query)
}

/** 缩略图 URL。`version` 可选：内容哈希/ mtime 哈希，同一资源同一版本只该有一个 URL。 */
export function mediaThumbUrl(assetId: string, tSec?: number, width?: number,
                              version?: string | number): string {
  const query = new URLSearchParams()
  if (tSec !== undefined) query.set('t_sec', thumbSec(tSec))
  if (width !== undefined) query.set('width', String(width))
  const token = versionToken(version)
  if (token) query.set('v', token)
  return withQuery(`/api/media/${encodeAssetId(assetId)}/thumb`, query)
}

/** 一组 asset_id → 稳定 key（排序去重）：版本缓存按它判断"要查的集合变没变"。 */
export function assetIdsKey(assetIds: string[]): string {
  return [...new Set(assetIds.filter(Boolean))].sort().join('\n')
}

/** 从整张版本表里挑出这几个 asset 的子集（引用稳定就给同一份对象）。 */
export function versionsOf(versions: Record<string, string> | null | undefined,
                           assetIds: string[]): Record<string, string> {
  const out: Record<string, string> = {}
  if (!versions) return out
  for (const assetId of assetIds) {
    const version = versions[assetId]
    if (version) out[assetId] = version
  }
  return out
}
