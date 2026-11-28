/** 「识别当前空镜段字幕」：调只读 detect 接口，把结果并进字幕草稿（一次撤销、自动保存）。
 *  有旧行时先弹确认框（问清楚会替换几条），确认后只替换与这段空镜有交集的行。
 */

import { useCallback, useRef, useState } from 'react'
import { detectSubtitles, type DetectedSubtitleLine } from '../../api/clientSubtitles'
import type { SubtitleLine } from '../../api/types'
import { toast } from '../../lib/toast'
import type { SegmentView } from './editorModel'

export interface DetectConfirmState {
  index: number
  startFrame: number
  endFrame: number
  /** 这段空镜里已经有几条字幕会被替换。 */
  oldCount: number
}

export interface SubtitleDetect {
  /** 正在识别的区间段号；null = 没在识别（菜单据此显示"识别中…"）。 */
  detectingIndex: number | null
  /** 非空 = 等用户确认替换块里已有的 N 条字幕。 */
  confirm: DetectConfirmState | null
  requestDetect: (index: number) => void
  confirmDetect: () => void
  cancelDetect: () => void
}

export interface DetectArgs {
  projectId: string
  segments: SegmentView[]
  draftLines: SubtitleLine[]
  sourceAsset: string
  digital: boolean
  replaceRangeLines: (startFrame: number, endFrame: number, rows: DetectedSubtitleLine[]) => void
  /** 识别成功并写进草稿后调一下：把右栏切到字幕列表，用户能立刻看到/撤销。 */
  onDetected: () => void
  fail: (exc: unknown) => void
}

const NO_SCRIPT_TEXT = '这条片子没读到源片字幕，先重新分析一次'
const NO_LINES_TEXT = '这段原片没识别到字幕'

export function useDetectSubtitles(args: DetectArgs): SubtitleDetect {
  const [detectingIndex, setDetectingIndex] = useState<number | null>(null)
  const [confirm, setConfirm] = useState<DetectConfirmState | null>(null)
  // 异步识别回来时用最新一份草稿/工程上下文，避免闭包拿到旧值。
  const latest = useRef(args)
  latest.current = args

  const run = useCallback(async (index: number, startFrame: number, endFrame: number) => {
    setDetectingIndex(index)
    try {
      const result = await detectSubtitles(latest.current.projectId, startFrame, endFrame)
      if (result.reason === 'no_script') {
        toast('info', NO_SCRIPT_TEXT)
        return
      }
      if (result.lines.length === 0) {
        toast('info', NO_LINES_TEXT)
        return
      }
      latest.current.replaceRangeLines(startFrame, endFrame, result.lines)
      latest.current.onDetected()
      if (result.warnings.length > 0) toast('info', result.warnings[0])
      toast('ok', `已识别 ${result.lines.length} 条字幕`)
    } catch (exc) {
      latest.current.fail(exc)
    } finally {
      setDetectingIndex(null)
    }
  }, [])

  const requestDetect = useCallback((index: number) => {
    const current = latest.current
    if (detectingIndex !== null) return
    const segment = current.segments[index]
    if (!segment || segment.kept || !current.sourceAsset || current.digital) return
    const start = segment.startFrame
    const end = segment.endFrame
    const oldCount = current.draftLines.filter((line) =>
      line.start_frame < end && start < line.end_frame).length
    if (oldCount > 0) {
      setConfirm({ index, startFrame: start, endFrame: end, oldCount })
      return
    }
    void run(index, start, end)
  }, [detectingIndex, run])

  const confirmDetect = useCallback(() => {
    const pending = confirm
    if (!pending) return
    setConfirm(null)
    void run(pending.index, pending.startFrame, pending.endFrame)
  }, [confirm, run])

  const cancelDetect = useCallback(() => setConfirm(null), [])

  return { detectingIndex, confirm, requestDetect, confirmDetect, cancelDetect }
}
