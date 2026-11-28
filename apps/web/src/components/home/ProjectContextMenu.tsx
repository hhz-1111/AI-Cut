/** 首页工程卡的右键菜单：详情 / 重命名 / 删除。 */

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ProjectDetail } from '../../api/types'
import { useEscapeKey } from '../../hooks/useEscapeKey'

export interface ProjectMenuAnchor {
  project: ProjectDetail
  x: number
  y: number
}

export interface ProjectContextMenuProps {
  anchor: ProjectMenuAnchor
  onInfo: (project: ProjectDetail) => void
  onRename: (project: ProjectDetail) => void
  onDelete: (project: ProjectDetail) => void
  onClose: () => void
}

const VIEWPORT_MARGIN = 8

function placeInViewport(x: number, y: number, width: number, height: number) {
  return {
    left: Math.max(VIEWPORT_MARGIN, Math.min(x, window.innerWidth - width - VIEWPORT_MARGIN)),
    top: Math.max(VIEWPORT_MARGIN, Math.min(y, window.innerHeight - height - VIEWPORT_MARGIN)),
  }
}

/** ESC / 滚动 / 改路由都关掉菜单：菜单是贴在光标上的，位置一变化就失效了。 */
function useCloseOnInterrupt(onClose: () => void): void {
  useEscapeKey(true, onClose)
  useEffect(() => {
    const onScrollOrResize = () => onClose()
    const onHashChange = () => onClose()
    window.addEventListener('scroll', onScrollOrResize, true)
    window.addEventListener('resize', onScrollOrResize)
    window.addEventListener('hashchange', onHashChange)
    return () => {
      window.removeEventListener('scroll', onScrollOrResize, true)
      window.removeEventListener('resize', onScrollOrResize)
      window.removeEventListener('hashchange', onHashChange)
    }
  }, [onClose])
}

export function ProjectContextMenu({
  anchor, onInfo, onRename, onDelete, onClose,
}: ProjectContextMenuProps) {
  const menuRef = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ left: anchor.x, top: anchor.y })
  useCloseOnInterrupt(onClose)

  // 渲染出来量到宽高后再夹回视口，贴着右/下边缘右键时不会跑出屏幕
  useLayoutEffect(() => {
    const box = menuRef.current?.getBoundingClientRect()
    if (box) setPos(placeInViewport(anchor.x, anchor.y, box.width, box.height))
  }, [anchor.x, anchor.y])

  return (
    <>
      <div className="recent-menu-mask" role="presentation" onClick={onClose}
        onContextMenu={(event) => { event.preventDefault(); onClose() }} />
      <div className="recent-menu" role="menu" ref={menuRef} style={{ left: pos.left, top: pos.top }}>
        <button type="button" role="menuitem" onClick={() => onInfo(anchor.project)}>详情</button>
        <button type="button" role="menuitem" onClick={() => onRename(anchor.project)}>重命名</button>
        <button type="button" role="menuitem" className="danger" onClick={() => onDelete(anchor.project)}>
          删除
        </button>
      </div>
    </>
  )
}
