import type { ReactNode } from 'react'
import type { LibraryOverview } from '../api/types'
import { AppSidebar, type ShellPage } from './AppSidebar'
import '../styles/shell.css'

interface AppShellProps {
  active: ShellPage
  overview: LibraryOverview | null
  /** 素材库内容更宽，首页收窄一点更好读。 */
  wide?: boolean
  children: ReactNode
}

export function AppShell({ active, overview, wide, children }: AppShellProps) {
  return (
    <div className="shell">
      <AppSidebar active={active} overview={overview} />
      <main className="shell-main">
        <div className={wide ? 'shell-inner shell-inner-wide' : 'shell-inner'}>{children}</div>
      </main>
    </div>
  )
}
