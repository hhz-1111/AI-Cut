/** 手动编辑器的写操作底座：时间轴写串行队列 + 字幕自动保存防抖。纯逻辑，不碰 UI。 */

import { useCallback, useEffect, useMemo, useRef } from 'react'
import { saveTimeline } from '../../api/client'
import type { ProjectDetail, SubtitleLine, SubtitleStyleSpec, Timeline } from '../../api/types'
import { debounce } from '../../lib/debounce'
import { normalizeSubtitleStyle, sameSubtitleStyle } from '../../lib/subtitleStyle'
import { subtitleLines } from '../../lib/timeline'
import { linesEqual } from './subtitleModel'

/** 改完字停手多久自动保存。太短会边打字边写盘，太长离开页面容易丢。 */
export const AUTOSAVE_DELAY_MS = 1200

export interface TimelineWrites {
  /** 最近一次已知的工程（含本会话写回后的最新版本）。 */
  current: () => ProjectDetail | null
  /** React 渲染同步：只接受不比现有更旧的版本。 */
  sync: (project: ProjectDetail | null) => void
  /** 自己写完：强制更新，并记住这个版本是本会话写的，不是外部改动。 */
  apply: (project: ProjectDetail) => void
  /** 这个版本是不是本会话自己写出来的。 */
  isOwned: (version: number) => boolean
  /** 时间轴写操作串行化：一次只跑一个。 */
  run: <T>(task: () => Promise<T>) => Promise<T>
}

/** 所有时间轴写的唯一入口。一条 promise 链串行执行，保证每次都拿最新 version。 */
export function useTimelineWrites(): TimelineWrites {
  const projectRef = useRef<ProjectDetail | null>(null)
  const ownedVersionRef = useRef<number | null>(null)
  const tailRef = useRef<Promise<void>>(Promise.resolve())

  const sync = useCallback((project: ProjectDetail | null) => {
    if (!project) return
    const current = projectRef.current
    if (current && project.id === current.id && project.version < current.version) return
    projectRef.current = project
  }, [])

  const apply = useCallback((project: ProjectDetail) => {
    projectRef.current = project
    ownedVersionRef.current = project.version
  }, [])

  const run = useCallback(<T,>(task: () => Promise<T>): Promise<T> => {
    const next = tailRef.current.then(task, task)
    tailRef.current = next.then(() => undefined, () => undefined)
    return next
  }, [])

  return useMemo(
    () => ({
      current: () => projectRef.current,
      sync,
      apply,
      isOwned: (version: number) => ownedVersionRef.current === version,
      run,
    }),
    [apply, run, sync],
  )
}

export interface SubtitleSnapshot {
  lines: SubtitleLine[]
  style: SubtitleStyleSpec
  burnIn: boolean
}

export const EMPTY_SUBTITLE_SNAPSHOT: SubtitleSnapshot = {
  lines: [],
  style: normalizeSubtitleStyle(null),
  burnIn: false,
}

export function snapshotOfSubtitles(timeline: Timeline): SubtitleSnapshot {
  return {
    lines: subtitleLines(timeline),
    style: normalizeSubtitleStyle(timeline.subtitles.style),
    burnIn: Boolean(timeline.subtitles.enabled),
  }
}

export function sameSubtitleSnapshot(left: SubtitleSnapshot, right: SubtitleSnapshot): boolean {
  return left.burnIn === right.burnIn
    && sameSubtitleStyle(left.style, right.style)
    && linesEqual(left.lines, right.lines)
}

export function timelineWithSubtitles(timeline: Timeline, snapshot: SubtitleSnapshot,
                                     styleSource?: Record<string, unknown>): Timeline {
  const subtitles: Timeline['subtitles'] = {
    ...timeline.subtitles,
    enabled: snapshot.burnIn,
    lines: snapshot.lines,
    style: snapshot.style,
  }
  // 动画只绑在单条字幕上（lines[].animation）。老数据里可能有全片 animation，
  // 写回时清掉，免得"明明只给一条配了动画，结果全片都在动"。
  delete subtitles.animation
  // 用户手动动过样式：打上 manual，后端自动量测就不会再覆盖它
  if (styleSource) subtitles.style_source = styleSource
  return { ...timeline, subtitles }
}

export interface SubtitleSaveRequest {
  projectId: string
  writes: TimelineWrites
  draft: SubtitleSnapshot
  saved: SubtitleSnapshot
  onSaving: (saving: boolean) => void
  onSaved: (snapshot: SubtitleSnapshot) => void
  onProject: (project: ProjectDetail) => void
  onFail: (exc: unknown) => void
}

/** 立刻存一次字幕（不排队；调用方要么已经在队列里，要么自己包 run）。失败返回 null。 */
export async function saveSubtitlesNow(request: SubtitleSaveRequest): Promise<ProjectDetail | null> {
  const latest = request.writes.current()
  if (!latest) return null
  if (sameSubtitleSnapshot(request.draft, request.saved)) return latest
  request.onSaving(true)
  try {
    // 样式被用户改过就记 manual：自动量测只覆盖"没有来源"的老工程，不能冲掉用户手调的样式
    const styleChanged = !sameSubtitleStyle(request.draft.style, request.saved.style)
    const timeline = timelineWithSubtitles(
      latest.timeline, request.draft,
      styleChanged ? { kind: 'manual' } : undefined)
    const { version } = await saveTimeline(request.projectId, timeline, latest.version)
    const next: ProjectDetail = { ...latest, timeline, version }
    request.writes.apply(next)
    request.onSaved(request.draft)
    request.onProject(next)
    return next
  } catch (exc) {
    request.onFail(exc)
    return null
  } finally {
    request.onSaving(false)
  }
}

/** 草稿停了就自动存；生成/渲染等占用期间先别写，同一个草稿失败后不自动重试。 */
export function useSubtitleAutosave(
  draftKey: string,
  dirty: boolean,
  blocked: boolean,
  flush: () => void,
): void {
  const flushRef = useRef(flush)
  const attemptedRef = useRef('')
  /** 输入法选词期间不能存：存的是半截文字，回填还会打断选词。 */
  const composingRef = useRef(false)
  flushRef.current = flush

  useEffect(() => {
    const start = () => { composingRef.current = true }
    const end = () => { composingRef.current = false }
    window.addEventListener('compositionstart', start, true)
    window.addEventListener('compositionend', end, true)
    return () => {
      window.removeEventListener('compositionstart', start, true)
      window.removeEventListener('compositionend', end, true)
    }
  }, [])

  useEffect(() => {
    if (!dirty || blocked || composingRef.current) return
    if (attemptedRef.current === draftKey) return
    return debounce(() => {
      // 定时器到点时还在选词：等 compositionend 后草稿变化会再排一次
      if (composingRef.current) return
      attemptedRef.current = draftKey
      flushRef.current()
    }, AUTOSAVE_DELAY_MS)
  }, [blocked, dirty, draftKey])
}

/** 切走/关页面之前补存一次：页面隐藏和卸载由浏览器保证触发。 */
export function useFlushWhenHidden(flush: () => void, isDirty: () => boolean): void {
  const flushRef = useRef(flush)
  const dirtyRef = useRef(isDirty)
  flushRef.current = flush
  dirtyRef.current = isDirty
  useEffect(() => {
    const flushIfDirty = () => {
      if (dirtyRef.current()) flushRef.current()
    }
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') flushIfDirty()
    }
    window.addEventListener('pagehide', flushIfDirty)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      window.removeEventListener('pagehide', flushIfDirty)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [])
}

/** 点预览/导出前先把字幕存下来；存失败就不继续（错误状态已经显示在顶栏）。 */
export function useFlushThen<T>(
  flush: () => Promise<ProjectDetail | null>,
  action: (value: T) => void,
): (value: T) => void {
  return useCallback((value: T) => {
    void flush().then((latest) => {
      if (latest) action(value)
    })
  }, [action, flush])
}
