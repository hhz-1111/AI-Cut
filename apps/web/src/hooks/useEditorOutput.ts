/**
 * 成片打开/导出：同版本、同角标设置的成片已经存在就直接看结果，否则打开导出弹窗重新渲染。
 * 弹窗状态在 useExportRunner；这里只管"什么时候打开、打开后怎么刷新工程"。
 */

import { useCallback, useMemo, useState, type MutableRefObject } from 'react'
import { getProject } from '../api/client'
import type { ProjectDetail, RenderResult } from '../api/types'
import { toast } from '../lib/toast'
import type { BusyKind, OutputKind } from '../components/editor/editorModel'
import { reusableOutput, savedSettingsOf } from '../components/editor/exportModel'

interface UseEditorOutputArgs {
  projectId: string
  project: ProjectDetail | null
  subtitlesDirty: boolean
  persistSubtitles: () => Promise<ProjectDetail | null>
  setProject: (project: ProjectDetail) => void
  busyRef: MutableRefObject<boolean>
  setBusy: (kind: BusyKind) => void
  fail: (exc: unknown) => void
}

/** 弹窗打开时带过去的上下文（EditorOverlays 原样转给 ExportDialog）。 */
export interface EditorExportState {
  kind: OutputKind
  /** 命中可复用成片时直接展示结果，不再渲染。 */
  seed: RenderResult | null
  onBusy: (busy: boolean) => void
  refresh: () => void
}

export function useEditorOutput(args: UseEditorOutputArgs) {
  const { projectId, busyRef, setBusy, setProject } = args
  const [output, setOutput] = useState<EditorExportState | null>(null)

  const existing = useMemo(
    () => (args.subtitlesDirty ? null : reusableOutput(args.project, savedSettingsOf(args.project))),
    [args.project, args.subtitlesDirty],
  )

  const onBusy = useCallback((busy: boolean) => {
    busyRef.current = busy
    setBusy(busy ? 'render' : '')
  }, [busyRef, setBusy])

  /** 渲染成功后重新拉工程：顶栏的"已出片/复用"和成片记录都靠这份新数据。 */
  const refresh = useCallback(() => {
    void getProject(projectId).then(setProject).catch(() => undefined)
  }, [projectId, setProject])

  const open = useCallback(async (kind: OutputKind) => {
    if (busyRef.current) return
    let latest = args.project
    if (args.subtitlesDirty) {
      latest = await args.persistSubtitles()
      if (!latest) return
    }
    if (kind === 'preview') {
      const reusable = reusableOutput(latest, savedSettingsOf(latest))
      if (reusable) {
        setOutput({ kind, seed: reusable, onBusy, refresh })
        toast('ok', '这条片子已经出过，直接看')
        return
      }
    }
    setOutput({ kind, seed: null, onBusy, refresh })
  }, [args, busyRef, onBusy, refresh])

  return {
    output,
    existing,
    requestExport: (kind: OutputKind) => void open(kind),
    closeOutput: () => setOutput(null),
  }
}
