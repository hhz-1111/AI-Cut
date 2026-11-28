/** 时间轴快捷键下拉：所有快捷键集中在这里，点开才显示；面板按视口定位，四条边都不许出屏。 */

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useEscapeKey } from '../../hooks/useEscapeKey'
import { Icon } from '../ui/Icon'

interface ShortcutRow {
  action: string
  keys: string
}

const GROUPS: Array<{ title: string; rows: ShortcutRow[] }> = [
  {
    title: '播放与定位',
    rows: [
      { action: '播放 / 暂停', keys: '空格' },
      { action: '前进 / 后退 1 帧', keys: '← / →' },
      { action: '前进 / 后退 5 帧', keys: 'Shift + ← / →' },
      { action: '上 / 下一段', keys: '↑ / ↓' },
      { action: '片头 / 片尾', keys: 'Home / End' },
    ],
  },
  {
    title: '编辑',
    rows: [
      { action: '在播放头拆分', keys: 'Ctrl + B' },
      { action: '删除选中块', keys: 'Delete' },
      { action: '撤销 / 重做', keys: 'Ctrl + Z / Ctrl + Shift + Z' },
      { action: '打开空镜右键菜单', keys: '鼠标右键' },
    ],
  },
  {
    title: '视图',
    rows: [
      { action: '放大 / 缩小', keys: '+ / -' },
      { action: '适配全片', keys: 'Shift + Z' },
      { action: '吸附开关', keys: 'N' },
      { action: '预览轴开关', keys: 'Shift + P' },
    ],
  },
]

/** 面板离视口四边至少留这么多，别贴边被裁。 */
const PANEL_MARGIN = 8
/** 面板和触发按钮之间留一点缝。 */
const PANEL_GAP = 6

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), Math.max(min, max))
}

export function TimelineShortcutsHelp() {
  const [open, setOpen] = useState(false)
  const [position, setPosition] = useState<{ left: number; top: number } | null>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)

  /** 以按钮位置为锚点，把面板整体 clamp 进视口（左/上/下三条边都要管）。 */
  const placePanel = () => {
    const button = buttonRef.current
    const panel = panelRef.current
    if (!button || !panel) return
    const rect = button.getBoundingClientRect()
    setPosition({
      left: clamp(rect.left, PANEL_MARGIN,
        window.innerWidth - panel.offsetWidth - PANEL_MARGIN),
      top: clamp(rect.bottom + PANEL_GAP, PANEL_MARGIN,
        window.innerHeight - panel.offsetHeight - PANEL_MARGIN),
    })
  }

  useLayoutEffect(() => {
    if (!open) {
      setPosition(null)
      return
    }
    placePanel()
    window.addEventListener('resize', placePanel)
    return () => window.removeEventListener('resize', placePanel)
  }, [open])

  useEscapeKey(open, () => setOpen(false))
  useEffect(() => {
    if (!open) return
    const onPointerDown = (event: PointerEvent) => {
      const node = event.target as Node
      if (rootRef.current?.contains(node) || panelRef.current?.contains(node)) return
      setOpen(false)
    }
    window.addEventListener('pointerdown', onPointerDown)
    return () => window.removeEventListener('pointerdown', onPointerDown)
  }, [open])

  return (
    <div className="ed-tl-help" ref={rootRef}>
      <button
        ref={buttonRef}
        type="button"
        className={open ? 'ed-tl-icon-btn on' : 'ed-tl-icon-btn'}
        aria-expanded={open}
        aria-haspopup="dialog"
        title="查看所有快捷键"
        onClick={() => setOpen((value) => !value)}
      >
        <Icon name="list" size={14} />
        <span>快捷键</span>
        <Icon name="chevron-down" size={12} />
      </button>
      {open && createPortal(
        <div
          ref={panelRef}
          className="ed-tl-help-panel"
          role="dialog"
          aria-label="时间轴快捷键"
          style={{
            position: 'fixed',
            right: 'auto',
            bottom: 'auto',
            left: position?.left ?? 0,
            top: position?.top ?? 0,
            maxHeight: `calc(100vh - ${PANEL_MARGIN * 2}px)`,
            maxWidth: `calc(100vw - ${PANEL_MARGIN * 2}px)`,
            overflowY: 'auto',
          }}
        >
          {GROUPS.map((group) => (
            <section key={group.title}>
              <h4>{group.title}</h4>
              {group.rows.map((row) => (
                <div className="ed-tl-help-row" key={row.action}>
                  <span>{row.action}</span>
                  <kbd>{row.keys}</kbd>
                </div>
              ))}
            </section>
          ))}
        </div>,
        document.body,
      )}
    </div>
  )
}
