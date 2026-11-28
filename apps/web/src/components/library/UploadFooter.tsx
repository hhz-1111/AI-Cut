/** 上传弹窗底部：一句提示 + 取消 / 确认上传。
 *
 * 注意按钮是「确认上传」而不是「开始上传」：文件在选进来的时候就已经传到暂存区了，
 * 这一步是把**人核对过的分类**定下来、真正搬进素材库。
 */

import { formatBytes } from '../../lib/format'
import type { UploadFormModel } from './useUploadForm'

function hintOf(form: UploadFormModel): string {
  const rows = form.upload.rows
  if (!form.hasCategories) return '这个项目还没有分类，先去新建一个分类再来传'
  if (rows.length === 0) return '选好文件后会自动传上去让 AI 认分类，认完再确认'
  const bytes = rows.reduce((sum, row) => sum + row.file.size, 0)
  const ready = rows.filter((row) => row.status === 'ready').length
  const undone = rows.filter((row) => row.status === 'ready' && !row.category).length
  const parts = [`${rows.length} 个文件 · 共 ${formatBytes(bytes)}`]
  if (undone > 0) parts.push(`${undone} 条还没选分类`)
  else if (ready > 0) parts.push(`可以确认 ${ready} 条`)
  return parts.join(' · ')
}

export function UploadFooter({ form }: { form: UploadFormModel }) {
  const { upload } = form

  if (upload.outcome) {
    const done = upload.outcome.uploaded.length
    const failed = upload.outcome.failed.length
    return (
      <>
        <span className="hint">
          {done} 条已入库{failed > 0 ? ` · ${failed} 条失败` : ''}
        </span>
        <button type="button" className="btn btn-primary" onClick={form.close}>
          关闭
        </button>
      </>
    )
  }

  return (
    <>
      <span className="hint">{hintOf(form)}</span>
      <button type="button" className="btn btn-ghost" onClick={form.close} disabled={upload.busy}>
        取消
      </button>
      <button
        type="button"
        className="btn btn-primary"
        disabled={!form.canConfirm || upload.busy}
        onClick={() => void form.confirm()}
      >
        {upload.busy ? '处理中…' : '确认上传'}
      </button>
    </>
  )
}
