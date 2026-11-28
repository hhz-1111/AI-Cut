/** 手动精修页的两个"方案/字幕重建"动作。从 useEditor 拆出来，避免那个文件越写越长。 */

import { useCallback, useState, type MutableRefObject } from 'react'
import { applyPlan, getProject } from '../api/client'
import { rebuildProjectSubtitles } from '../api/clientSubtitles'
import type { ProjectDetail } from '../api/types'
import type { BusyKind } from '../components/editor/editorModel'
import type { TimelineWrites } from '../components/editor/subtitleAutosave'
import { rebuildAfterApply } from '../lib/planRebuild'
import type { StoredPlan } from '../lib/storage'
import { toast } from '../lib/toast'

export interface PlanActionsArgs {
  projectId: string
  plan: StoredPlan | null
  writes: TimelineWrites
  /** 先把字幕 flush 到时间轴，返回最新工程（失败返回 null）。 */
  saveSubtitles: () => Promise<ProjectDetail | null>
  busyRef: MutableRefObject<boolean>
  setBusy: (kind: BusyKind) => void
  setBanner: (text: string) => void
  setProject: (project: ProjectDetail) => void
  fail: (exc: unknown) => void
}

export interface PlanActions {
  /** 把后端最近方案写进时间轴（空镜/素材），随后按原片重建字幕。 */
  applyLatestPlan: () => Promise<void>
  /** 只按原片重建字幕（会覆盖手动改过的文字，调用前 UI 要确认）。 */
  rebuildSubtitles: () => Promise<void>
  rebuilding: boolean
}

export function usePlanActions(args: PlanActionsArgs): PlanActions {
  const { projectId, plan, writes, saveSubtitles } = args
  const [rebuilding, setRebuilding] = useState(false)
  const { busyRef, fail, setBanner, setBusy, setProject } = args

  const applyLatestPlan = useCallback(async () => {
    if (!plan || busyRef.current) return
    busyRef.current = true
    setBusy('apply')
    setBanner('')
    try {
      await writes.run(async () => {
        const base = await saveSubtitles()
        if (!base) {
          setBanner('字幕还没保存成功，先别套用方案；点顶栏「保存失败」重试')
          return
        }
        const result = await applyPlan(projectId, {
          version: base.version, job_id: plan.jobId,
          overrides: {}, skips: [], merges: [], subtitles_mode: 'keep',
        })
        // 只套方案不重建字幕的话，旧 OCR 文本会一直留着（用户实测过"套用了字幕还是旧的"）
        const rebuilt = await rebuildAfterApply(projectId, result.version)
        const fresh = await getProject(projectId)
        writes.sync(fresh)
        setProject(fresh)
        const lines = rebuilt ? ` · 重建 ${rebuilt.subtitle_lines} 条字幕` : ' · 字幕沿用旧的'
        toast('ok', `已套用最新方案：${result.brolls} 段空镜${lines}`)
        const warnings = [...result.warnings, ...(rebuilt?.warnings ?? [])]
        if (!rebuilt) warnings.push('字幕重建没成功，请到字幕 tab 点「按原片重建字幕」')
        if (warnings.length > 0) setBanner(warnings.join('；'))
      })
    } catch (exc) {
      fail(exc)
    } finally {
      busyRef.current = false
      setBusy('')
    }
  }, [busyRef, fail, plan, projectId, saveSubtitles, setBanner, setBusy, setProject, writes])

  const rebuildSubtitles = useCallback(async () => {
    if (busyRef.current) return
    busyRef.current = true
    setRebuilding(true)
    setBusy('apply')
    setBanner('')
    try {
      await writes.run(async () => {
        const base = await saveSubtitles()
        if (!base) {
          setBanner('字幕还没保存成功，先别重建字幕')
          return
        }
        try {
          const result = await rebuildProjectSubtitles(projectId, base.version)
          const fresh = await getProject(projectId)
          writes.apply(fresh)
          setProject(fresh)
          toast('ok', `已按原片重建 ${result.subtitle_lines} 条字幕`)
          if (result.warnings.length > 0) setBanner(result.warnings.join('；'))
        } catch (exc) {
          setBanner(`字幕重建没成功：${(exc as Error).message}。可以先手动改字幕`)
        }
      })
    } catch (exc) {
      fail(exc)
    } finally {
      busyRef.current = false
      setRebuilding(false)
      setBusy('')
    }
  }, [busyRef, fail, projectId, saveSubtitles, setBanner, setBusy, setProject, writes])

  return { applyLatestPlan, rebuildSubtitles, rebuilding }
}
