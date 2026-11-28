/**
 * 空镜区间行的右键菜单。定位逻辑跟时间轴右键菜单一致（fixed + 点外面关 + Esc 关）。
 * 挂到 .ed-content 下面而不是 document.body：深色变量只在这个作用域里，
 * 挂 body 会退回浅色；导出/历史那些弹层保持浅色，这里不是弹层。
 */

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useEscapeKey } from '../../hooks/useEscapeKey'

export interface SegmentMenuState {
  x: number
  y: number
  index: number
}

export interface SegmentMenuProps {
  menu: SegmentMenuState | null
  busy: boolean
  kept: boolean
  canSplit: boolean
  canMerge: boolean
  canRestore: boolean
  /** 有源片、非数字人、可编辑：才让点「识别当前空镜段字幕」。 */
  canDetect: boolean
  detecting: boolean
  onClose: () => void
  onChooseMaterial: () => void
  onKeep: () => void
  onUnkeep: () => void
  onRestore: () => void
  onSplit: () => void
  onMerge: () => void
  onDelete: () => void
  onDetectSubtitles: () => void
}

interface MenuItem {
  label: string
  danger?: boolean
  disabled?: boolean
  onClick: () => void
}

const EDGE_PAD = 8

function itemsOf(props: SegmentMenuProps): MenuItem[] {
  const items: MenuItem[] = [
    { label: '换素材…', onClick: props.onChooseMaterial },
  ]
  if (props.kept) items.push({ label: '恢复替换', onClick: props.onUnkeep })
  else items.push({ label: '保留原空镜', onClick: props.onKeep })
  items.push({
    label: props.detecting ? '识别字幕中…' : '识别字幕',
    disabled: !props.canDetect || props.kept || props.detecting,
    onClick: props.onDetectSubtitles,
  })
  if (props.canRestore) items.push({ label: '恢复 AI', onClick: props.onRestore })
  if (props.canSplit) items.push({ label: '在播放头拆分', onClick: props.onSplit })
  if (props.canMerge) items.push({ label: '合并下一段', onClick: props.onMerge })
  items.push({ label: '删除这一段', danger: true, onClick: props.onDelete })
  return items
}

export function SegmentContextMenu(props: SegmentMenuProps) {
  const { menu, busy, onClose } = props
  const ref = useRef<HTMLDivElement>(null)
  const [position, setPosition] = useState({ x: 0, y: 0 })

  useLayoutEffect(() => {
    if (!menu) return
    const width = ref.current?.offsetWidth ?? 180
    const height = ref.current?.offsetHeight ?? 240
    setPosition({
      x: Math.min(menu.x, window.innerWidth - width - EDGE_PAD),
      y: Math.min(menu.y, window.innerHeight - height - EDGE_PAD),
    })
  }, [menu])

  useEscapeKey(menu !== null, onClose)
  useEffect(() => {
    if (!menu) return
    const close = () => onClose()
    window.addEventListener('pointerdown', close)
    window.addEventListener('resize', close)
    window.addEventListener('scroll', close, true)
    return () => {
      window.removeEventListener('pointerdown', close)
      window.removeEventListener('resize', close)
      window.removeEventListener('scroll', close, true)
    }
  }, [menu, onClose])

  if (!menu) return null
  const items = itemsOf(props)
  return createPortal(
    <div
      ref={ref}
      className="ed-seg-menu"
      style={{ left: position.x, top: position.y }}
      onPointerDown={(event) => event.stopPropagation()}
      role="menu"
    >
      {items.map((item) => (
        <button
          key={item.label}
          type="button"
          className={item.danger ? 'ed-seg-menu-item danger' : 'ed-seg-menu-item'}
          disabled={busy || Boolean(item.disabled)}
          role="menuitem"
          onClick={() => {
            item.onClick()
            onClose()
          }}
        >
          {item.label}
        </button>
      ))}
    </div>,
    document.querySelector('.ed-content') ?? document.body,
  )
}
