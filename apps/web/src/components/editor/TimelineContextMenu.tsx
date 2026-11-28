/** 时间轴右键菜单。位置用 fixed，滚出视口或按 Esc 自动关。 */

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useEscapeKey } from '../../hooks/useEscapeKey'

export interface TimelineMenuItem {
  label: string
  onSelect: () => void
  danger?: boolean
  disabled?: boolean
}

export interface TimelineMenuState {
  x: number
  y: number
  items: TimelineMenuItem[]
}

interface Props {
  menu: TimelineMenuState | null
  onClose: () => void
}

const EDGE_PAD = 8

export function TimelineContextMenu({ menu, onClose }: Props) {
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
  return createPortal(
    <div
      ref={ref}
      className="ed-tl-menu"
      style={{ left: position.x, top: position.y }}
      onPointerDown={(event) => event.stopPropagation()}
      role="menu"
    >
      {menu.items.map((item) => (
        <button
          key={item.label}
          type="button"
          className={item.danger ? 'ed-tl-menu-item danger' : 'ed-tl-menu-item'}
          disabled={item.disabled}
          onClick={() => {
            item.onSelect()
            onClose()
          }}
          role="menuitem"
        >
          {item.label}
        </button>
      ))}
    </div>,
    document.body,
  )
}
