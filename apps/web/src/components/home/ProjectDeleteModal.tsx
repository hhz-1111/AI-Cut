/** 删除工程：工程和成片记录一起删，素材库不受影响。 */

import { useState } from 'react'
import { deleteProject } from '../../api/client'
import type { ProjectDetail } from '../../api/types'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'

export interface ProjectDeleteModalProps {
  project: ProjectDetail
  onClose: () => void
  onDeleted: () => void
}

export function ProjectDeleteModal({ project, onClose, onDeleted }: ProjectDeleteModalProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function remove() {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await deleteProject(project.id)
      toast('ok', '工程已删除')
      onDeleted()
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
      title="删除工程"
      width={480}
      dismissible={!busy}
      footer={(
        <>
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>取消</button>
          <button type="button" className="btn btn-danger" disabled={busy}
            onClick={() => void remove()}>
            {busy ? '正在删除…' : '删除工程'}
          </button>
        </>
      )}
    >
      <p className="proj-delete-name">{project.title || project.id}</p>
      <div className="proj-delete-note">
        <Icon name="warning" size={15} />
        <span>
          删掉的是这个工程和它的成片记录；素材库里的空镜不受影响。删除不能恢复。
        </span>
      </div>
      {error && (
        <div className="home-error">
          <Icon name="warning" size={15} />
          <span>{error}</span>
        </div>
      )}
    </Modal>
  )
}
