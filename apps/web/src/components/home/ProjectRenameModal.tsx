/** 重命名工程：只改展示名，不动时间轴和成片。 */

import { useState } from 'react'
import { renameProject } from '../../api/client'
import type { ProjectDetail } from '../../api/types'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'

const TITLE_MAX = 60

export interface ProjectRenameModalProps {
  project: ProjectDetail
  onClose: () => void
  onRenamed: () => void
}

export function ProjectRenameModal({ project, onClose, onRenamed }: ProjectRenameModalProps) {
  const [title, setTitle] = useState(project.title || project.id)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit() {
    if (busy) return
    const next = title.trim()
    if (!next) {
      setError('工程名不能为空')
      return
    }
    if (next.length > TITLE_MAX) {
      setError(`工程名最多 ${TITLE_MAX} 个字`)
      return
    }
    setBusy(true)
    setError('')
    try {
      await renameProject(project.id, next)
      toast('ok', '工程已重命名')
      onRenamed()
    } catch (exc) {
      const text = describeError(exc)
      setError(text)
      toast('error', text)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="重命名工程"
      width={460}
      dismissible={!busy}
      footer={(
        <>
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>取消</button>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void submit()}>
            {busy ? '保存中…' : '保存'}
          </button>
        </>
      )}
    >
      <div className="field">
        <label>工程名</label>
        <input
          className="input"
          value={title}
          maxLength={TITLE_MAX}
          disabled={busy}
          autoFocus
          onChange={(event) => setTitle(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') void submit()
          }}
        />
      </div>
      <p className="proj-form-hint">最多 {TITLE_MAX} 个字。只改展示名，素材和成片都不受影响。</p>
      {error && (
        <div className="home-error">
          <Icon name="warning" size={15} />
          <span>{error}</span>
        </div>
      )}
    </Modal>
  )
}
