/**
 * 编辑页四区骨架：左（空镜区间）/ 中（预览）/ 右（面板）/ 下（时间轴）。
 * 只摆位置、记栏宽，不碰任何业务状态；栏宽存 localStorage，拖分隔条改，双击复位。
 */

import { useCallback, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react'

export interface EditorLayoutProps {
  left: ReactNode
  stage: ReactNode
  panel: ReactNode
  dock: ReactNode
}

interface Sizes {
  leftW: number
  rightW: number
  dockH: number
}

const KEY_LEFT = 'cut.editor.leftW'
const KEY_RIGHT = 'cut.editor.rightW'
const KEY_DOCK = 'cut.editor.dockH'

const LEFT_MIN = 240
const LEFT_MAX = 460
const RIGHT_MIN = 380
const RIGHT_MAX = 760
const DOCK_MIN = 240
/** 时间轴最多占 55% 屏高，再高预览就没地方了。 */
const DOCK_RATIO = 0.55

/** 默认尺寸按屏宽分档（交接文档 §3.4）。 */
function presetSizes(viewportWidth: number): Sizes {
  if (viewportWidth >= 1800) return { leftW: 300, rightW: 620, dockH: 320 }
  if (viewportWidth >= 1500) return { leftW: 300, rightW: 560, dockH: 300 }
  return { leftW: 280, rightW: 480, dockH: 280 }
}

function dockMax(): number {
  return Math.round(window.innerHeight * DOCK_RATIO)
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function readSaved(key: string, fallback: number, min: number, max: number): number {
  const saved = Number(window.localStorage.getItem(key))
  if (!Number.isFinite(saved) || saved <= 0) return fallback
  return clamp(saved, min, max)
}

function initialSizes(): Sizes {
  const preset = presetSizes(window.innerWidth)
  return {
    leftW: readSaved(KEY_LEFT, preset.leftW, LEFT_MIN, LEFT_MAX),
    rightW: readSaved(KEY_RIGHT, preset.rightW, RIGHT_MIN, RIGHT_MAX),
    dockH: readSaved(KEY_DOCK, preset.dockH, DOCK_MIN, dockMax()),
  }
}

function save(key: string, value: number) {
  window.localStorage.setItem(key, String(value))
}

/** 按下分隔条后跟着指针走，松手才落盘。 */
function trackDrag(
  event: PointerEvent,
  onMove: (dx: number, dy: number) => void,
  onEnd: () => void,
) {
  event.preventDefault()
  const startX = event.clientX
  const startY = event.clientY
  const move = (moveEvent: globalThis.PointerEvent) => {
    onMove(moveEvent.clientX - startX, moveEvent.clientY - startY)
  }
  const end = () => {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', end)
    onEnd()
  }
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', end)
}

export function EditorLayout({ left, stage, panel, dock }: EditorLayoutProps) {
  const [sizes, setSizes] = useState<Sizes>(initialSizes)

  // 指针移动时按起始值算，不受中间渲染影响；松手把最终值写进 localStorage。
  const dragLeft = useCallback((event: PointerEvent) => {
    const base = sizes.leftW
    let next = base
    trackDrag(
      event,
      (dx) => {
        next = clamp(base + dx, LEFT_MIN, LEFT_MAX)
        setSizes((current) => ({ ...current, leftW: next }))
      },
      () => save(KEY_LEFT, next),
    )
  }, [sizes.leftW])

  const dragRight = useCallback((event: PointerEvent) => {
    const base = sizes.rightW
    let next = base
    trackDrag(
      event,
      (dx) => {
        // 分隔条往左拖 = 右栏变宽
        next = clamp(base - dx, RIGHT_MIN, RIGHT_MAX)
        setSizes((current) => ({ ...current, rightW: next }))
      },
      () => save(KEY_RIGHT, next),
    )
  }, [sizes.rightW])

  const dragDock = useCallback((event: PointerEvent) => {
    const base = sizes.dockH
    let next = base
    trackDrag(
      event,
      (_dx, dy) => {
        // 分隔条往上拖 = 时间轴变高
        next = clamp(base - dy, DOCK_MIN, dockMax())
        setSizes((current) => ({ ...current, dockH: next }))
      },
      () => save(KEY_DOCK, next),
    )
  }, [sizes.dockH])

  const reset = useCallback(() => {
    const preset = presetSizes(window.innerWidth)
    setSizes(preset)
    save(KEY_LEFT, preset.leftW)
    save(KEY_RIGHT, preset.rightW)
    save(KEY_DOCK, preset.dockH)
  }, [])

  const style = {
    '--ed-left-w': `${sizes.leftW}px`,
    '--ed-right-w': `${sizes.rightW}px`,
    '--ed-dock-h': `${sizes.dockH}px`,
  } as CSSProperties

  return (
    <div className="ed-layout" style={style}>
      <div className="ed-slot ed-slot-left">{left}</div>
      <div
        className="ed-split ed-split-x left"
        role="separator"
        aria-orientation="vertical"
        aria-label="调整左栏宽度"
        title="拖动调整左栏宽度，双击复位"
        onPointerDown={dragLeft}
        onDoubleClick={reset}
      />
      <div className="ed-slot ed-slot-stage">{stage}</div>
      <div
        className="ed-split ed-split-x right"
        role="separator"
        aria-orientation="vertical"
        aria-label="调整右栏宽度"
        title="拖动调整右栏宽度，双击复位"
        onPointerDown={dragRight}
        onDoubleClick={reset}
      />
      <div className="ed-slot ed-slot-panel">{panel}</div>
      <div
        className="ed-split ed-split-y"
        role="separator"
        aria-orientation="horizontal"
        aria-label="调整时间轴高度"
        title="拖动调整时间轴高度，双击复位"
        onPointerDown={dragDock}
        onDoubleClick={reset}
      />
      <div className="ed-slot ed-slot-dock">{dock}</div>
    </div>
  )
}
