/** 选择保存文件夹：自己在页面最上层画一个中文浏览器，不弹系统对话框。
 *
 * 系统对话框有两个问题（用户 2026-11-05 反馈）：会跑到浏览器后面看不见；界面语言
 * 跟着 Windows 走，英文系统上全是英文。这里只调后端列目录，界面全中文。
 */

import { useEffect, useState } from 'react'
import { listFolders, type FolderListing } from '../../api/clientExport'
import { describeError } from '../../lib/errors'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'

export interface FolderPickerProps {
  open: boolean
  initialPath: string
  onPick: (path: string) => void
  onClose: () => void
}

function PathBar({ path, onUp }: { path: string; onUp: () => void }) {
  return (
    <div className="fp-path-row">
      <button type="button" className="btn btn-sm" onClick={onUp}>
        <Icon name="chevron-left" size={13} />
        上一级
      </button>
      <span className="fp-path" title={path}>{path}</span>
    </div>
  )
}

function FolderRow({ name, path, onOpen }: { name: string; path: string; onOpen: () => void }) {
  return (
    <button type="button" className="fp-item" title={path} onClick={onOpen}>
      <Icon name="folder" size={15} />
      <span>{name}</span>
      <Icon name="chevron-right" size={14} />
    </button>
  )
}

export function FolderPicker(props: FolderPickerProps) {
  const [listing, setListing] = useState<FolderListing | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!props.open) return
    setListing(null)
    void load(props.initialPath)
  }, [props.open, props.initialPath])

  async function load(path: string) {
    setLoading(true)
    setError('')
    try {
      setListing(await listFolders(path))
    } catch (exc) {
      setError(describeError(exc))
    } finally {
      setLoading(false)
    }
  }

  function choose() {
    const path = listing?.path ?? ''
    if (!path) return
    props.onPick(path)
    props.onClose()
  }

  const roots = listing?.roots ?? []
  const items = listing?.items ?? []
  const current = listing?.path ?? ''
  const canChoose = Boolean(current) && !loading

  return (
    <Modal
      open={props.open}
      onClose={props.onClose}
      title="选择保存文件夹"
      subtitle="选中一个文件夹，成片会复制一份进去"
      width={620}
      footer={
        <>
          <span className="hint">{current || '先选一个磁盘或常用位置'}</span>
          <button type="button" className="btn btn-sm" onClick={props.onClose}>
            取消
          </button>
          <button type="button" className="btn btn-sm btn-primary"
            disabled={!canChoose} onClick={choose}>
            使用这个文件夹
          </button>
        </>
      }
    >
      {error && (
        <div className="fp-error">
          <Icon name="warning" size={15} />
          <span>{error}</span>
          <button type="button" className="btn btn-sm" onClick={() => void load(current)}>
            重试
          </button>
        </div>
      )}
      {current && (
        <PathBar path={current}
          onUp={() => void load(listing?.parent ?? '')} />
      )}
      {loading ? (
        <p className="fp-empty">正在读文件夹…</p>
      ) : (
        <div className="fp-list">
          {roots.length === 0 && items.length === 0 && (
            <p className="fp-empty">
              这个文件夹下面没有子文件夹。可以直接点「使用这个文件夹」。
            </p>
          )}
          {roots.map((item) => (
            <FolderRow key={item.path} name={item.name} path={item.path}
              onOpen={() => void load(item.path)} />
          ))}
          {items.map((item) => (
            <FolderRow key={item.path} name={item.name} path={item.path}
              onOpen={() => void load(item.path)} />
          ))}
        </div>
      )}
    </Modal>
  )
}
