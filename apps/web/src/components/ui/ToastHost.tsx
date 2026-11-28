import { useEffect, useState } from 'react'
import { dismissToast, subscribeToasts, type ToastItem } from '../../lib/toast'
import { Icon } from './Icon'

const ICON_OF = { ok: 'check', error: 'warning', info: 'info' } as const

export function ToastHost() {
  const [items, setItems] = useState<ToastItem[]>([])
  useEffect(() => subscribeToasts(setItems), [])

  if (items.length === 0) return null
  return (
    <div className="toast-host">
      {items.map((item) => (
        <div
          key={item.id}
          className={`toast toast-${item.kind}`}
          onClick={() => dismissToast(item.id)}
        >
          <Icon name={ICON_OF[item.kind]} size={16} />
          <span>{item.text}</span>
        </div>
      ))}
    </div>
  )
}
