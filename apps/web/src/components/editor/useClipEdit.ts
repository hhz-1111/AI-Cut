/**
 * 原片剪辑（删段）：把 clips 算好，一次 POST 写回；字幕要不要跟着移由后端算。
 *
 * 全项目只有这里会改 timeline.base.clips —— 框选删空镜/字幕不走这里（成片时长不变）。
 * 磁吸开：剩下片段从 0 重新首尾相接；删完字幕默认不动，后端响应告诉我们「几条没跟着移」，
 * 用户点「一起移」才发第二次请求（带第一次响应的 removed_ranges）。
 */

import { useCallback, useRef, useState } from 'react'
import { getProject } from '../../api/client'
import { saveClips } from '../../api/clientClips'
import { ApiError } from '../../api/http'
import type { ProjectDetail } from '../../api/types'
import type { Clip, ClipSaveRequest, ClipSaveResponse } from '../../api/typesClips'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'

export interface ClipShiftPrompt {
  notMoved: number
  removedRanges: Array<[number, number]>
}

export interface ClipEdit {
  clips: Clip[]
  saving: boolean
  /** 剪掉成片 [startFrame, endFrame)，磁吸：后面的片段整体前移。 */
  removeRange: (startFrame: number, endFrame: number) => Promise<boolean>
  /** 被删区间后面有字幕没动：等用户点「一起移」。 */
  prompt: ClipShiftPrompt | null
  shiftSubtitles: () => Promise<boolean>
  dismissPrompt: () => void
}

/** base → 片段表。老工程没有 clips 就按 in_frame/out_frame 补一条（跟后端一个口径）。 */
export function clipsOfBase(base: Record<string, unknown> | undefined,
                            durationFrames: number): Clip[] {
  const raw = base?.clips
  if (Array.isArray(raw) && raw.length > 0) return raw as Clip[]
  const inFrame = Number(base?.in_frame ?? 0) || 0
  const outFrame = Number(base?.out_frame ?? 0) || inFrame + Math.max(0, durationFrames)
  return [{
    timeline_start: 0, timeline_end: Math.max(0, outFrame - inFrame),
    source_in: inFrame, source_out: inFrame + Math.max(0, outFrame - inFrame),
  }]
}

/** 从片段表里剪掉成片 [startFrame, endFrame)，剩下的磁吸到 0 重排。 */
export function cutClips(clips: Clip[], startFrame: number, endFrame: number): Clip[] {
  const next: Clip[] = []
  let cursor = 0
  for (const clip of clips) {
    const cutBegin = Math.max(clip.timeline_start, startFrame)
    const cutEnd = Math.min(clip.timeline_end, endFrame)
    if (cutEnd <= cutBegin) {
      const length = clip.timeline_end - clip.timeline_start
      next.push({
        timeline_start: cursor, timeline_end: cursor + length,
        source_in: clip.source_in, source_out: clip.source_out,
      })
      cursor += length
      continue
    }
    const head = cutBegin - clip.timeline_start
    if (head > 0) {
      next.push({
        timeline_start: cursor, timeline_end: cursor + head,
        source_in: clip.source_in, source_out: clip.source_in + head,
      })
      cursor += head
    }
    const tail = clip.timeline_end - cutEnd
    if (tail > 0) {
      const sourceStart = clip.source_in + (cutEnd - clip.timeline_start)
      next.push({
        timeline_start: cursor, timeline_end: cursor + tail,
        source_in: sourceStart, source_out: sourceStart + tail,
      })
      cursor += tail
    }
  }
  return next
}

export function useClipEdit(project: ProjectDetail | null,
                            applyProject: (next: ProjectDetail) => void): ClipEdit {
  const [saving, setSaving] = useState(false)
  const [prompt, setPrompt] = useState<ClipShiftPrompt | null>(null)
  const projectRef = useRef(project)
  const savingRef = useRef(false)
  projectRef.current = project

  const send = useCallback(async (clips: Clip[], mode: 'keep' | 'shift',
                                 removedRanges?: Array<[number, number]>): Promise<boolean> => {
    const latest = projectRef.current
    if (!latest || savingRef.current) return false
    savingRef.current = true
    setSaving(true)
    try {
      const body: ClipSaveRequest = { version: latest.version, clips, subtitle_mode: mode }
      if (removedRanges) body.removed_ranges = removedRanges
      const result: ClipSaveResponse = await saveClips(latest.id, body)
      applyProject(await getProject(latest.id))
      const keep = mode === 'keep' && result.subtitle_not_moved > 0
        && result.removed_ranges.length > 0
      setPrompt(keep ? { notMoved: result.subtitle_not_moved,
                         removedRanges: result.removed_ranges } : null)
      return true
    } catch (exc) {
      setPrompt(null)
      // 409 = 有别的东西刚改过工程：别自动重试覆盖，让用户自己再来一次
      toast('error', exc instanceof ApiError && exc.status === 409
        ? '有别的操作刚改过工程，请重试'
        : describeError(exc))
      return false
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }, [applyProject])

  const removeRange = useCallback(async (startFrame: number, endFrame: number) => {
    const latest = projectRef.current
    if (!latest) return false
    const clips = cutClips(
      clipsOfBase(latest.timeline.base, latest.timeline.duration_frames), startFrame, endFrame)
    if (clips.length === 0) {
      toast('info', '不能把整条原片都剪掉，至少留一段画面')
      return false
    }
    return send(clips, 'keep')
  }, [send])

  const shiftSubtitles = useCallback(async () => {
    const latest = projectRef.current
    if (!latest || !prompt) return false
    const clips = clipsOfBase(latest.timeline.base, latest.timeline.duration_frames)
    return send(clips, 'shift', prompt.removedRanges)
  }, [prompt, send])

  return {
    clips: project ? clipsOfBase(project.timeline.base, project.timeline.duration_frames) : [],
    saving,
    removeRange,
    prompt,
    shiftSubtitles,
    dismissPrompt: () => setPrompt(null),
  }
}
