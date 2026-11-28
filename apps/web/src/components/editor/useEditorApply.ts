/**
 * 首次进页：有 AI plan 但时间轴还空着时，自动 apply-plan 生成一次空镜+字幕。
 * 之后所有手动编辑都走 broll-intervals，不再经过 apply-plan。
 */

import { useCallback, type MutableRefObject } from 'react'
import { applyPlan, getProject } from '../../api/client'
import type { ProjectDetail } from '../../api/types'
import type { StoredPlan } from '../../lib/storage'
import { toast } from '../../lib/toast'
import type { BusyKind } from './editorModel'

interface EditorApplyArgs {
  projectId: string
  plan: StoredPlan | null
  project: ProjectDetail | null
  busyRef: MutableRefObject<boolean>
  setBusy: (kind: BusyKind) => void
  setProject: (project: ProjectDetail) => void
  setBanner: (text: string) => void
  fail: (exc: unknown) => void
}

export function useEditorApply(args: EditorApplyArgs) {
  const { projectId, plan, project, busyRef, setBusy, setProject, setBanner, fail } = args

  const generateInitial = useCallback(async (): Promise<ProjectDetail | null> => {
    if (!plan || !project || busyRef.current) return null
    busyRef.current = true
    setBusy('generate')
    setBanner('')
    try {
      const result = await applyPlan(projectId, {
        version: project.version,
        job_id: plan.jobId,
        overrides: {},
        skips: [],
        subtitles_mode: 'regenerate',
      })
      const fresh = await getProject(projectId)
      setProject(fresh)
      toast('ok', `已生成 ${result.brolls} 段空镜和 ${result.subtitle_lines} 条字幕`)
      if (result.warnings.length > 0) {
        setBanner(result.warnings.join('；'))
        toast('info', result.warnings[0])
      }
      return fresh
    } catch (exc) {
      fail(exc)
      return null
    } finally {
      busyRef.current = false
      setBusy('')
    }
  }, [busyRef, fail, plan, project, projectId, setBanner, setBusy, setProject])

  return { generateInitial }
}
