import type { ReactNode } from 'react'
import { Icon } from '../ui/Icon'

export interface AutoTopBarProps {
  projectId: string
  title: string
  subtitle?: string
  right?: ReactNode
}

export function AutoTopBar({ projectId, title, subtitle, right }: AutoTopBarProps) {
  return (
    <header className="topbar">
      <a className="back" href={`#/p/${encodeURIComponent(projectId)}/analyze`}>
        <Icon name="chevron-left" size={16} />
        返回分析
      </a>
      <div className="crumb">
        {title}
        {subtitle && (
          <>
            <span className="dot-sep">·</span>
            <span className="muted" style={{ fontWeight: 400 }}>
              {subtitle}
            </span>
          </>
        )}
      </div>
      <div className="spacer" />
      {right}
    </header>
  )
}
