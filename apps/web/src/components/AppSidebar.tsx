import { useEffect, useState } from 'react'
import { getKeyStatuses, type KeyStatuses } from '../api/clientSettings'
import type { LibraryOverview } from '../api/types'
import { SettingsModal } from './SettingsModal'
import { Icon, type IconName } from './ui/Icon'

export type ShellPage = 'home' | 'library' | 'digitalHuman'

interface NavEntry {
  page: ShellPage
  href: string
  label: string
  icon: IconName
}

const NAV_ENTRIES: NavEntry[] = [
  { page: 'home', href: '#/', label: '智能换空镜', icon: 'grid' },
  { page: 'digitalHuman', href: '#/digital-human', label: '数字人成片', icon: 'user' },
  { page: 'library', href: '#/library', label: '素材库', icon: 'folder' },
]

function NavLink({ entry, active, overview }: {
  entry: NavEntry
  active: ShellPage
  overview: LibraryOverview | null
}) {
  const on = entry.page === active
  const badge = entry.page === 'library' && overview ? overview.total : null
  return (
    <a
      className={`side-link${on ? ' on' : ''}`}
      href={entry.href}
      title={entry.label}
      aria-current={on ? 'page' : undefined}
    >
      <Icon name={entry.icon} size={17} />
      <span className="side-link-label">{entry.label}</span>
      {badge !== null && <span className="side-count">{badge}</span>}
    </a>
  )
}

function SideNav({ active, overview }: { active: ShellPage; overview: LibraryOverview | null }) {
  return (
    <nav className="side-nav" aria-label="主导航">
      <span className="side-label">工作区</span>
      {NAV_ENTRIES.map((entry) => (
        <NavLink key={entry.page} entry={entry} active={active} overview={overview} />
      ))}
    </nav>
  )
}

export function AppSidebar({ active, overview }: {
  active: ShellPage
  overview: LibraryOverview | null
}) {
  const [statuses, setStatuses] = useState<KeyStatuses | null>(null)
  const [setting, setSetting] = useState(false)

  useEffect(() => {
    getKeyStatuses().then(setStatuses).catch(() => setStatuses(null))
  }, [])

  return (
    <aside className="side">
      <a className="side-brand" href="#/">
        <span className="side-mark">
          <img src="/icon-64.png" alt="" width={34} height={34} />
        </span>
        <span className="side-brand-copy">
          <strong>Cut</strong>
          <small>口播视频空镜翻新</small>
        </span>
      </a>
      <SideNav active={active} overview={overview} />
      <button type="button" className="side-link side-foot"
              onClick={() => setSetting(true)} title="设置">
        <Icon name="sparkles" size={17} />
        <span className="side-link-label">设置</span>
        <span className={statuses?.vision.configured ? 'side-dot ok' : 'side-dot'} />
      </button>
      {setting && statuses && (
        <SettingsModal statuses={statuses} onClose={() => setSetting(false)}
                       onChanged={setStatuses} />
      )}
    </aside>
  )
}
