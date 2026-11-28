/** 素材内容版本：给缩略图/文件 URL 加 `?v=`，换文件后 URL 变，浏览器不会拿旧缓存。
 *
 * 为什么要进程内全局缓存 + 在途去重：
 *   编辑器首页有好几个组件各自要版本（主编辑器、胶片条、预览、首页卡片…）。
 *   以前每个组件各发一次 `/media/versions`，同一个 asset 的版本被查 3 次；
 *   这里把"已查到的版本"和"正在查的请求"都放模块级，谁先问谁发，后面的直接复用。
 *
 * 为什么还要区分"没查过"和"确实没有版本"：
 *   缩略图 URL 在版本没到之前就先拼一份不带 v 的，等版本回来再换成带 v 的 ——
 *   同一张图两个 URL，浏览器缓存里是两份，同一帧就被请求两遍。
 *   所以 `readyFor(assetId)` 为 false 时调用方应该先别拼 URL（等几十毫秒），
 *   版本到了/确认没有（比如数字人原片目录不在素材库里）再拼。
 *
 * 只增不减：素材版本在一个会话里基本不变；换文件会换 version，重新分析时会重新问。
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import { getMediaVersions } from '../api/client'
import { assetIdsKey } from '../lib/mediaUrl'

/** 接口一次最多查 200 条；URL 别太长，100 个一批。 */
const CHUNK = 100

const known = new Map<string, string>()
/** 已经问过版本的 asset（返回空也算问过）：用来区分"还没查"和"确实没有版本"。 */
const settled = new Set<string>()
const inFlight = new Map<string, Promise<void>>()
/** 已经发出去、还没回来的 asset：后面几批别再重复问同一个 asset。 */
const requesting = new Set<string>()
const listeners = new Set<() => void>()
/** 同一轮渲染里可能有好几个组件各报一批 id：先攒到微任务末尾，合成一次请求。
 *  用微任务而不是定时器：定时器会把版本请求推后一两帧，胶片条这类"不等版本也先渲染"
 *  的组件会先拼出不带 v 的 URL，同一帧反而被请求两遍（实测 40 张都变成不带版本）。 */
const pending = new Set<string>()
let scheduled = false

function publish(): void {
  for (const listener of listeners) listener()
}

async function fetchChunks(assetIds: string[]): Promise<Record<string, string>> {
  const versions: Record<string, string> = {}
  for (let start = 0; start < assetIds.length; start += CHUNK) {
    const part = await getMediaVersions(assetIds.slice(start, start + CHUNK))
    Object.assign(versions, part)
  }
  return versions
}

function flushPending(): void {
  const missing = [...pending].filter((assetId) =>
    !known.has(assetId) && !settled.has(assetId) && !requesting.has(assetId))
  pending.clear()
  if (missing.length === 0) return
  const key = assetIdsKey(missing)
  if (inFlight.has(key)) return
  for (const assetId of missing) requesting.add(assetId)
  const job = fetchChunks(missing.sort())
    .then((rows) => {
      for (const assetId of missing) settled.add(assetId)
      for (const [assetId, version] of Object.entries(rows)) {
        if (version) known.set(assetId, version)
      }
      publish()
    })
    .catch(() => {
      // 版本接口失败（后端忙/断网）不能把预览永远卡死：当"没有版本"放行，
      // 播放器用不带 v 的 URL 照样能加载文件；刷新页面后模块缓存重置会重新问。
      for (const assetId of missing) settled.add(assetId)
      publish()
    })
    .finally(() => {
      for (const assetId of missing) requesting.delete(assetId)
      inFlight.delete(key)
    })
  inFlight.set(key, job)
}

/** 把还没查过的 asset 记下来；同一轮渲染的几批会合并成一次请求。 */
export function ensureMediaVersions(assetIds: string[]): void {
  for (const assetId of assetIds) {
    if (assetId && !known.has(assetId) && !settled.has(assetId)) pending.add(assetId)
  }
  if (pending.size === 0 || scheduled) return
  scheduled = true
  // 等这一轮 effect 都跑完再发：编辑器同时挂载的组件会各报一批，合成一次。
  Promise.resolve().then(() => {
    scheduled = false
    flushPending()
  })
}

export interface MediaVersionInfo {
  /** `asset_id -> content_hash`，只包含已查到的。 */
  versions: Record<string, string>
  /** 版本问过了（有值或确认没有）没有。false = 先别拼 URL，等下一次 publish。 */
  readyFor: (assetId: string) => boolean
}

/**
 * 传一组 asset_id，返回版本表和"某个 asset 能不能拼 URL 了"。
 * 没版本时 versions 里没有它（调用方用旧 URL 也只能在 readyFor=true 之后拼）。
 */
export function useMediaVersionInfo(assetIds: string[]): MediaVersionInfo {
  const key = assetIdsKey(assetIds)
  const ids = useMemo(() => (key ? key.split('\n') : []), [key])
  // snapshot 是模块级缓存的版本号：publish 后强制重算返回的子集/readyFor
  const [snapshot, setSnapshot] = useState(0)

  useEffect(() => {
    const listener = () => setSnapshot((value) => value + 1)
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  }, [])

  useEffect(() => {
    if (ids.length > 0) ensureMediaVersions(ids)
  }, [ids])

  const versions = useMemo(() => {
    void snapshot // 依赖它：known 更新后要重新取子集
    const out: Record<string, string> = {}
    for (const assetId of ids) {
      const version = known.get(assetId)
      if (version) out[assetId] = version
    }
    return out
  }, [ids, snapshot])

  const readyFor = useCallback((assetId: string) => {
    void snapshot
    return known.has(assetId) || settled.has(assetId)
  }, [snapshot])

  return useMemo(() => ({ versions, readyFor }), [versions, readyFor])
}

/** 只要版本表的老接口（调用方不关心"还没查完"这个状态）。 */
export function useMediaVersions(assetIds: string[]): Record<string, string> {
  return useMediaVersionInfo(assetIds).versions
}
