import type { ReactNode } from 'react'
import { Icon } from '../ui/Icon'

export interface AnalyzeTopBarProps {
  title: string
  subtitle?: string
  right?: ReactNode
}

export function AnalyzeTopBar({ title, subtitle, right }: AnalyzeTopBarProps) {
  return (
    <header className="topbar">
      <a className="back" href="#/">
        <Icon name="chevron-left" size={16} />
        返回首页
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
