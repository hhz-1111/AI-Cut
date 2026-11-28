import { useState } from 'react'
import { createCategory } from '../../api/client'
import type { LibraryProject } from '../../api/types'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'

/** 分类名最多 10 个字：侧边栏 236px 宽要能完整显示（和后端校验保持一致）。 */
const NAME_MAX = 10

interface CategoryDraft {
  name: string
  note: string
}

const EMPTY_DRAFT: CategoryDraft = { name: '', note: '' }

const NOTE_PLACEHOLDER =
  '写具体：画面里有谁（老师/学员/素人）、几个人、什么场景（教室/舞台/居家/户外）、在做什么动作。\n' +
  '例：画面里只有老师一个人，正在演示普拉提动作。不是学员、不是带练。'

function CategoryInput({ label, value, placeholder, maxLength, onChange }: {
  label: string
  value: string
  placeholder: string
  maxLength?: number
  onChange: (value: string) => void
}) {
  return (
    <div className="field">
      <label>{label}</label>
      <input
        className="input"
        value={value}
        placeholder={placeholder}
        maxLength={maxLength}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  )
}

function CategoryNote({ value, onChange }: {
  value: string
  onChange: (value: string) => void
}) {
  return (
    <div className="field">
      <label>画面细节说明（必填，AI 会读）</label>
      <textarea
        className="input"
        rows={5}
        value={value}
        placeholder={NOTE_PLACEHOLDER}
        onChange={(event) => onChange(event.target.value)}
      />
      <p className="hint" style={{ marginTop: 6, lineHeight: 1.7 }}>
        描述得越具体，AI 越能看懂画面：谁出镜、几个人、什么场景、在做什么。
        这段说明会直接决定 AI 怎么理解这条分类下的素材，也影响配镜。
      </p>
    </div>
  )
}

function CategoryFooter({ busy, onClose, onSubmit }: {
  busy: boolean
  onClose: () => void
  onSubmit: () => void
}) {
  return (
    <>
      <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>
        取消
      </button>
      <button type="button" className="btn btn-primary" disabled={busy} onClick={onSubmit}>
        {busy ? '正在新建…' : '新建分类'}
      </button>
    </>
  )
}

export interface CreateCategoryModalProps {
  projectId: string
  projects: LibraryProject[]
  onClose: () => void
  onCreated: (name: string) => void
}

export function CreateCategoryModal({ projectId, projects, onClose, onCreated }: CreateCategoryModalProps) {
  const [draft, setDraft] = useState<CategoryDraft>(EMPTY_DRAFT)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const project = projects.find((item) => item.id === projectId)

  function patchDraft(patch: Partial<CategoryDraft>) {
    setDraft((prev) => ({ ...prev, ...patch }))
  }

  async function submit() {
    if (busy) return
    const name = draft.name.trim()
    if (!name) {
      setError('分类名不能为空')
      return
    }
    if (name.length > NAME_MAX) {
      setError(`分类名最多 ${NAME_MAX} 个字（现在 ${name.length} 个）`)
      return
    }
    if (!draft.note.trim()) {
      setError('画面细节说明不能为空：AI 靠它理解这条分类下的素材')
      return
    }
    setBusy(true)
    setError('')
    try {
      const result = await createCategory({
        project: projectId,
        name,
        note: draft.note.trim(),
      })
      toast('ok', `分类「${result.category.name}」建好了`)
      onCreated(result.category.name)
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
      title="新建空镜分类"
      width={620}
      footer={<CategoryFooter busy={busy} onClose={onClose} onSubmit={() => void submit()} />}
    >
      <CategoryInput
        label={`分类名（最多 ${NAME_MAX} 个字，侧边栏要完整显示）`}
        value={draft.name}
        maxLength={NAME_MAX}
        placeholder={project?.categories[0]
          ? `比如：${project.categories[0].name}（换成你的新分类名）`
          : '比如：老师带学员练习'}
        onChange={(value) => patchDraft({ name: value })}
      />
      <CategoryNote value={draft.note} onChange={(value) => patchDraft({ note: value })} />
      {error && (
        <div className="up-error-strip">
          <Icon name="warning" size={15} />
          <span>{error}</span>
        </div>
      )}
    </Modal>
  )
}
