import { useState } from 'react'
import { mediaFileUrl, mediaThumbUrl, trashMaterial } from '../../api/client'
import { moveMaterials } from '../../api/clientLibraryOps'
import type { MaterialItem } from '../../api/types'
import { describeError } from '../../lib/errors'
import { flattenCategories } from '../../lib/categoryTree'
import { toast } from '../../lib/toast'
import { useMaterialProfile } from '../../hooks/useMaterialProfile'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'
import {
  addedText,
  categoryText,
  durationText,
  resolutionText,
  uploadedText,
  usedText,
} from './materialMeta'

function InfoGrid({ material }: { material: MaterialItem }) {
  const rows: Array<[string, string]> = [
    ['时长', durationText(material.duration_sec)],
    ['分辨率', resolutionText(material)],
    ['分类路径', categoryText(material)],
    ['项目', material.project || '—'],
    [
      '加入时间',
      material.uploaded_at
        ? `${addedText(material)}（上传 ${uploadedText(material)}）`
        : addedText(material),
    ],
  ]
  return (
    <dl className="detail-grid">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function ChipRow({ label, values }: { label: string; values: string[] }) {
  if (values.length === 0) return null
  return (
    <div className="detail-tags">
      <span className="detail-label">{label}</span>
      {values.map((value) => (
        <span className="chip" key={value}>
          {value}
        </span>
      ))}
    </div>
  )
}

/** 画面解析：把 AI 补充的属性列出来（分类是用户定的，不在这里重复）。 */
function VisualGrid({ material }: { material: MaterialItem }) {
  const rows: Array<[string, string]> = [
    ['人数', material.people],
    ['身份关系', material.roles],
    ['场景尺度', material.scene_scale],
    ['场景', material.setting],
    ['动作', material.action],
    ['补充', material.shot_notes],
  ]
  const visible = rows.filter(([, value]) => value)
  if (visible.length === 0) return null
  return (
    <dl className="detail-grid">
      {visible.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  )
}

const IGNORE_KEY = 'cut.material.conflict.ignored.v1'

function ignoreToken(material: MaterialItem): string {
  return `${material.asset_id}::${material.suggested_category}`
}

function readIgnored(): string[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(IGNORE_KEY) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === 'string') : []
  } catch {
    return []
  }
}

function rememberIgnored(token: string): void {
  try {
    const next = [token, ...readIgnored().filter((item) => item !== token)].slice(0, 200)
    localStorage.setItem(IGNORE_KEY, JSON.stringify(next))
  } catch {
    // 隐私模式写不了就算了，下一次还会提示
  }
}

function ConflictCard({ material, onChanged, onClose }: {
  material: MaterialItem
  onChanged: () => void
  onClose: () => void
}) {
  const [ignored, setIgnored] = useState(() => readIgnored().includes(ignoreToken(material)))
  const [moving, setMoving] = useState(false)
  const target = material.suggested_category

  async function move() {
    if (!target || moving) return
    setMoving(true)
    try {
      const result = await moveMaterials({
        assetIds: [material.asset_id],
        project: material.project,
        category: target,
      })
      if (result.failed.length > 0) {
        toast('error', result.failed[0].reason)
        setMoving(false)
        return
      }
      toast('ok', `改到「${target}」了`)
      onChanged()
      onClose()
    } catch (exc) {
      toast('error', describeError(exc))
      setMoving(false)
    }
  }

  if (!target || ignored) return null
  return (
    <div className="detail-conflict">
      <div>
        <strong>AI 觉得这条更像「{target}」</strong>
        {material.conflict_reason && <p>{material.conflict_reason}</p>}
        <p className="hint">分类以你上传时选的为准；这里只是提示，改不改你定。</p>
      </div>
      <div className="detail-conflict-actions">
        <button type="button" className="btn btn-sm btn-primary" disabled={moving} onClick={() => void move()}>
          {moving ? '改分类中…' : `改到「${target}」`}
        </button>
        <button type="button" className="btn btn-sm" disabled={moving}
          onClick={() => { rememberIgnored(ignoreToken(material)); setIgnored(true) }}>
          忽略
        </button>
      </div>
    </div>
  )
}

function ProfileSection({ material, onChanged, onClose }: {
  material: MaterialItem
  onChanged: () => void
  onClose: () => void
}) {
  const profile = useMaterialProfile(material.asset_id, material.profiled, onChanged)

  if (profile.running) {
    return (
      <div className="detail-empty">
        <span className="spinner spinner-sm" />
        <span>AI 正在理解视频，通常要十几秒，读完这里会变成画面解析。</span>
      </div>
    )
  }
  if (!profile.profiled) {
    return (
      <div className="detail-empty">
        <Icon name="info" size={16} />
        <span>{profile.error || '这条素材还没读懂。没读懂的素材不会被自动配镜选中。'}</span>
        <button type="button" className="btn btn-sm" onClick={profile.read}>
          开始读懂素材
        </button>
      </div>
    )
  }
  if (!material.profiled) {
    return (
      <div className="detail-empty">
        <Icon name="check" size={16} />
        <span>这条已经读懂了。关掉详情再打开，就能看到画面解析。</span>
      </div>
    )
  }
  return (
    <div className="detail-profile">
      {material.summary && <p>{material.summary}</p>}
      <VisualGrid material={material} />
      <ChipRow label="标签" values={material.tags} />
      <ChipRow label="适合配" values={material.intents} />
      {material.on_screen_text && (
        <div className="detail-screen">
          <span className="detail-label">画面文字</span>
          <p>{material.on_screen_text}</p>
        </div>
      )}
      <ConflictCard material={material} onChanged={onChanged} onClose={onClose} />
    </div>
  )
}

function CategoryWarning({ warning }: { warning: string }) {
  return (
    <div className="detail-conflict">
      <div>
        <strong>子目录没登记</strong>
        <p>{warning}</p>
        <p className="hint">这条素材暂时按父分类使用，不影响出片。</p>
      </div>
    </div>
  )
}

function DetailBody({ material, onChanged, onClose }: {
  material: MaterialItem
  onChanged: () => void
  onClose: () => void
}) {
  return (
    <>
      <div className="detail-top">
        <video
          className="detail-video"
          controls
          preload="none"
          src={mediaFileUrl(material.asset_id, undefined, material.content_hash)}
          poster={mediaThumbUrl(material.asset_id, 1, 320, material.content_hash)}
        />
        <div className="detail-side">
          <strong className="detail-name">{material.filename}</strong>
          <InfoGrid material={material} />
          <div className="detail-usage">
            <span className="info-pill">{usedText(material)}</span>
          </div>
        </div>
      </div>
      {material.category_warning && <CategoryWarning warning={material.category_warning} />}
      <div className="detail-section">
        <h3>
          <Icon name="sparkles" size={15} />
          AI 画面解析
        </h3>
        <ProfileSection material={material} onChanged={onChanged} onClose={onClose} />
      </div>
    </>
  )
}

function useMoveMaterial(material: MaterialItem, onMoved: () => void) {
  const [target, setTarget] = useState('')
  const [moving, setMoving] = useState(false)
  async function move() {
    if (!target) return
    setMoving(true)
    try {
      const result = await moveMaterials({
        assetIds: [material.asset_id],
        project: material.project,
        category: target,
      })
      if (result.failed.length > 0) {
        toast('error', result.failed[0].reason)
        setMoving(false)
        return
      }
      toast('ok', `挪到「${target}」了`)
      onMoved()
    } catch (exc) {
      toast('error', describeError(exc))
      setMoving(false)
    }
  }
  return { target, setTarget, moving, move }
}

function MoveRow({ material, categories, onMoved }: {
  material: MaterialItem
  categories: { name: string; short: string }[]
  onMoved: () => void
}) {
  const { target, setTarget, moving, move } = useMoveMaterial(material, onMoved)
  const options = flattenCategories(categories).filter((item) => item.name !== material.category)
  if (options.length === 0) return null
  return (
    <div className="detail-move">
      <span className="hint">换个分类放（文件会真的挪目录，素材 id 跟着变）</span>
      <select className="select" value={target} disabled={moving}
              onChange={(event) => setTarget(event.target.value)}>
        <option value="">移动到…</option>
        {options.map((item) => (
          <option key={item.name} value={item.name}>{item.name}</option>
        ))}
      </select>
      <button type="button" className="btn btn-sm" disabled={!target || moving} onClick={() => void move()}>
        {moving ? '挪动中…' : '移动'}
      </button>
    </div>
  )
}

function DetailFooter({ confirming, deleting, onRemove, onCancel, onClose }: {
  confirming: boolean
  deleting: boolean
  onRemove: () => void
  onCancel: () => void
  onClose: () => void
}) {
  return (
    <>
      <span className="hint">
        {confirming ? '确认后才会移进回收站，之后能恢复' : '删除只是移进回收站，之后能恢复'}
      </span>
      {confirming && (
        <button type="button" className="btn btn-ghost" disabled={deleting} onClick={onCancel}>
          取消
        </button>
      )}
      <button type="button" className="btn btn-danger" disabled={deleting} onClick={onRemove}>
        <Icon name="trash" size={15} />
        {confirming ? '确认移到回收站' : '移到回收站'}
      </button>
      <button type="button" className="btn" disabled={deleting} onClick={onClose}>
        关闭
      </button>
    </>
  )
}

export interface MaterialDetailModalProps {
  material: MaterialItem
  /** 这个项目下的分类（移动素材用） */
  categories: { name: string; short: string }[]
  onClose: () => void
  onChanged: () => void
}

export function MaterialDetailModal({ material, categories, onClose, onChanged }: MaterialDetailModalProps) {
  const [confirming, setConfirming] = useState(false)
  const [deleting, setDeleting] = useState(false)

  async function remove() {
    if (!confirming) {
      setConfirming(true)
      return
    }
    setDeleting(true)
    try {
      await trashMaterial(material.asset_id)
      toast('ok', `「${material.filename}」已移到回收站`)
      onChanged()
      onClose()
    } catch (exc) {
      toast('error', describeError(exc))
      setDeleting(false)
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="素材详情"
      subtitle={material.asset_id}
      width={860}
      footer={
        <DetailFooter
          confirming={confirming}
          deleting={deleting}
          onRemove={() => void remove()}
          onCancel={() => setConfirming(false)}
          onClose={onClose}
        />
      }
    >
      <DetailBody material={material} onChanged={onChanged} onClose={onClose} />
      <MoveRow material={material} categories={categories} onMoved={() => { onChanged(); onClose() }} />
    </Modal>
  )
}
