import { useEffect, type ReactNode } from 'react'
import { useEscapeKey } from '../../hooks/useEscapeKey'
import { Icon } from './Icon'

export interface ModalProps {
  open: boolean
  onClose: () => void
  title?: string
  subtitle?: string
  width?: number
  /** false = 正在忙，别让用户关掉（不画 X、点遮罩和 Esc 都不关） */
  dismissible?: boolean
  children: ReactNode
  footer?: ReactNode
}

function useBodyScrollLock(open: boolean): void {
  useEffect(() => {
    if (!open) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = previous
    }
  }, [open])
}

export function Modal({
  open, onClose, title, subtitle, width = 660, dismissible = true, children, footer,
}: ModalProps) {
  useBodyScrollLock(open)
  useEscapeKey(open && dismissible, onClose)
  if (!open) return null
  return (
    <div className="overlay" onClick={dismissible ? onClose : undefined}>
      <div
        className="dialog"
        style={{ width: `min(${width}px, 100%)` }}
        role="dialog"
        aria-modal="true"
        onClick={(event) => event.stopPropagation()}
      >
        {(title || subtitle) && (
          <div className="dlg-head">
            <div>
              {title && <h3>{title}</h3>}
              {subtitle && <p>{subtitle}</p>}
            </div>
            {dismissible && (
              <button type="button" className="dlg-close" onClick={onClose} aria-label="关闭">
                <Icon name="x" />
              </button>
            )}
          </div>
        )}
        <div className="dlg-body">{children}</div>
        {footer && <div className="dlg-foot">{footer}</div>}
      </div>
    </div>
  )
}
