/**
 * 审核台（最简）：未看/已通过只存浏览器，不写服务端；键盘只管
 * 上/下段、通过、换素材、播本段，和字幕/时间轴快捷键不抢键。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { SegmentView } from './editorModel'

const STORAGE_PREFIX = 'cut.review.v1.'
/** 审核记录按"起止帧"认段：拖过边界就是新的一段，要重新过一遍。 */
export function segmentReviewKey(segment: SegmentView): string {
  return `${segment.startFrame}:${segment.endFrame}`
}

function readReviewed(storageKey: string): string[] {
  if (!storageKey) return []
  try {
    const raw = window.localStorage.getItem(storageKey)
    const parsed: unknown = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === 'string')
      : []
  } catch {
    return []
  }
}

export interface ReviewMarks {
  reviewedCount: number
  isReviewed: (segment: SegmentView) => boolean
  toggle: (segment: SegmentView) => void
  mark: (segment: SegmentView) => void
  /** 当前段之后的下一个未通过段；都过了返回 null。 */
  nextUnreviewed: (afterIndex: number) => number | null
}

export function useReviewMarks(projectId: string, segments: SegmentView[]): ReviewMarks {
  const storageKey = projectId ? `${STORAGE_PREFIX}${projectId}` : ''
  // 编辑页是 key={projectId} 挂载的：切工程整页重建，这里直接按工程读一次就够。
  const [reviewed, setReviewed] = useState<string[]>(() => readReviewed(storageKey))
  const known = useMemo(() => new Set(reviewed), [reviewed])
  const save = useCallback((next: string[]) => {
    setReviewed(next)
    if (!storageKey) return
    try {
      window.localStorage.setItem(storageKey, JSON.stringify(next))
    } catch {
      // 隐私模式写不进去就只保留这次会话，不影响审核本身
    }
  }, [storageKey])
  const isReviewed = useCallback(
    (segment: SegmentView) => known.has(segmentReviewKey(segment)),
    [known],
  )
  const toggle = useCallback((segment: SegmentView) => {
    const key = segmentReviewKey(segment)
    save(known.has(key) ? reviewed.filter((item) => item !== key) : [...reviewed, key])
  }, [known, reviewed, save])
  const mark = useCallback((segment: SegmentView) => {
    const key = segmentReviewKey(segment)
    if (!known.has(key)) save([...reviewed, key])
  }, [known, reviewed, save])
  const nextUnreviewed = useCallback((afterIndex: number) => {
    for (let index = afterIndex + 1; index < segments.length; index += 1) {
      if (!known.has(segmentReviewKey(segments[index]))) return index
    }
    return null
  }, [known, segments])
  const reviewedCount = useMemo(
    () => segments.filter((segment) => known.has(segmentReviewKey(segment))).length,
    [known, segments],
  )
  return { reviewedCount, isReviewed, toggle, mark, nextUnreviewed }
}

export interface ReviewKeyArgs {
  enabled: boolean
  segments: SegmentView[]
  selectedIndex: number
  selectedSegment: SegmentView | null
  /** 选上/下一段（段首定位由调用方做）。 */
  onSelect: (index: number) => void
  /** F：标记当前段通过并跳到下一未审段（步骤在调用方）。 */
  onPass: () => void
  /** Enter：打开换素材入口。 */
  onOpenMaterial: () => void
}

function isEditable(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  if (!element) return false
  return element.tagName === 'INPUT' || element.tagName === 'TEXTAREA'
    || element.isContentEditable || element.tagName === 'SELECT'
}

/** 焦点在按钮/链接上时 Enter 该激活它自己，不抢。 */
function isInteractive(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  if (!element) return false
  return element.tagName === 'BUTTON' || element.tagName === 'A'
    || element.tagName === 'INPUT' || element.tagName === 'TEXTAREA'
    || element.tagName === 'SELECT'
}

export function useReviewKeys(args: ReviewKeyArgs): void {
  const latest = useRef(args)
  // 每次渲染后刷新，键盘监听只在 enabled 变化时重挂，不跟着播放/选中每帧重注册。
  useEffect(() => {
    latest.current = args
  })
  useEffect(() => {
    if (!args.enabled) return
    // 捕获阶段监听：空格要赶在时间轴原有的"播放/暂停"之前判断，避免按一下切两次。
    const onKeyDown = (event: KeyboardEvent) => {
      const current = latest.current
      if (!current.enabled || event.isComposing) return
      if (isEditable(event.target)) return
      if (event.ctrlKey || event.metaKey || event.altKey) return
      const key = event.key.toLowerCase()
      if ((key === 'j' || key === 'k') && current.segments.length > 0) {
        const direction = key === 'j' ? 1 : -1
        const from = current.segments.findIndex(
          (segment) => segment.index === current.selectedIndex,
        )
        const base = from >= 0 ? from : 0
        const next = Math.min(Math.max(base + direction, 0), current.segments.length - 1)
        if (next === base) return
        event.preventDefault()
        event.stopPropagation()
        current.onSelect(current.segments[next].index)
        return
      }
      if (key === 'f') {
        event.preventDefault()
        event.stopPropagation()
        current.onPass()
        return
      }
      if (key === 'enter' && !isInteractive(event.target)) {
        event.preventDefault()
        event.stopPropagation()
        current.onOpenMaterial()
        return
      }
      // 空格不在这里接管：播放/暂停一律走时间轴原有逻辑。
      // （以前这里会在"播放头不在选中段"时改成播选中段，用户按空格暂停在 10 秒，
      //   再按一次直接跳到选中段起点 —— 已删。）
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [args.enabled])
}
