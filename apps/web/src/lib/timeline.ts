/** 时间轴/分镜的小工具。页面只读时间轴，写回统一走后端 apply-plan。 */

import type { Broll, MatchPlan, MatchSegment, SubtitleLine, Timeline } from '../api/types'

export function segmentsOf(plan: MatchPlan | null | undefined): MatchSegment[] {
  return plan?.segments ?? []
}

/** 某一段分镜对应的 broll。新数据靠 semantics.segment_index，老数据靠 id 前缀。 */
export function brollsOfSegment(timeline: Timeline, index: number): Broll[] {
  const bySemantics = timeline.brolls.filter(
    (broll) => Number(broll.semantics?.segment_index) === index,
  )
  if (bySemantics.length > 0) return bySemantics
  const pattern = new RegExp(`^br_plan_${index + 1}(_|$)`)
  return timeline.brolls.filter((broll) => pattern.test(broll.id))
}

export function subtitleLines(timeline: Timeline): SubtitleLine[] {
  return timeline.subtitles.lines ?? []
}

export function replaceSubtitleLine(
  timeline: Timeline,
  lineId: string,
  patch: Partial<SubtitleLine>,
): Timeline {
  const lines = subtitleLines(timeline).map((line) =>
    line.id === lineId ? { ...line, ...patch } : line,
  )
  return { ...timeline, subtitles: { ...timeline.subtitles, lines } }
}

export function emptyTimeline(): Timeline {
  return {
    schema_version: '2.0',
    project_id: '',
    fps: '30',
    duration_frames: 0,
    canvas: { w: 1080, h: 1920, bg: '#000000' },
    base: {},
    brolls: [],
    subtitles: { enabled: false, lines: [] },
    audio_tracks: [],
    image_overlays: [],
  }
}
