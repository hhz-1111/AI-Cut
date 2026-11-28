/** 时间轴工具条（40px）：预览轴、吸附、快捷键、缩放滑块、拆分、撤销、重做。
 *  播放/时间码/画质已经挪到预览下方的 PlayerBar（全项目播放按钮只留那一处）。 */

import { Icon } from '../ui/Icon'
import { TimelineShortcutsHelp } from './TimelineShortcutsHelp'
import { MIN_VISIBLE_MINUTES } from './timelineViewport'

export interface TimelineHeadProps {
  zoom: number
  /** 缩放下限：一屏最多 MIN_VISIBLE_MINUTES 分钟。 */
  minZoom: number
  /** 当前容器宽度下能放大到的倍数（1 帧最多 8px）。 */
  maxZoom: number
  canOperate: boolean
  canSplit: boolean
  previewEnabled: boolean
  snapEnabled: boolean
  canUndo: boolean
  canRedo: boolean
  /** 缩放滑块拖到某个倍数（对数刻度，低倍区手感细）。 */
  onZoomTo: (zoom: number) => void
  onFit: () => void
  onTogglePreview: () => void
  onToggleSnap: () => void
  onSplit: () => void
  onUndo: () => void
  onRedo: () => void
}

const SLIDER_STEPS = 1000

/** 滑块按对数刻度映射：0 = 最小（一屏 30 分钟），1 = 最大（1 帧 8px）。 */
function toSlider(zoom: number, minZoom: number, maxZoom: number): number {
  if (maxZoom - minZoom < 1e-9) return 0
  const position = (Math.log(zoom / minZoom) / Math.log(maxZoom / minZoom)) * SLIDER_STEPS
  return Math.min(SLIDER_STEPS, Math.max(0, Math.round(position)))
}

function fromSlider(value: number, minZoom: number, maxZoom: number): number {
  if (maxZoom - minZoom < 1e-9) return maxZoom
  return minZoom * Math.pow(maxZoom / minZoom, value / SLIDER_STEPS)
}

/** 小于 1 倍时显示两位小数，否则一位就够（1 帧 8px 那档显示成 12.0×）。 */
function zoomLabel(zoom: number): string {
  return `${zoom >= 1 ? zoom.toFixed(1) : zoom.toFixed(2)}×`
}

function ZoomSlider(props: {
  zoom: number
  minZoom: number
  maxZoom: number
  onZoomTo: (zoom: number) => void
  onFit: () => void
}) {
  return (
    <div className="ed-tl-zoom"
      title={`时间轴缩放：最左 = 一屏 ${MIN_VISIBLE_MINUTES} 分钟，往右块变大；双击或右键复位全片`}>
      <input
        type="range"
        className="ed-tl-zoom-range"
        min={0}
        max={SLIDER_STEPS}
        value={toSlider(props.zoom, props.minZoom, props.maxZoom)}
        disabled={props.maxZoom - props.minZoom < 1e-9}
        aria-label="时间轴缩放"
        onChange={(event) => props.onZoomTo(
          fromSlider(Number(event.target.value), props.minZoom, props.maxZoom))}
        onDoubleClick={props.onFit}
        onContextMenu={(event) => {
          event.preventDefault()
          props.onFit()
        }}
      />
      <button type="button" className="ed-tl-zoom-value" title="适配全片（Shift+Z）"
        onClick={props.onFit}>
        {zoomLabel(props.zoom)}
      </button>
    </div>
  )
}

function IconButton(props: {
  label: string
  title: string
  icon: Parameters<typeof Icon>[0]['name']
  pressed?: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      className={props.pressed ? 'ed-tl-icon-btn on' : 'ed-tl-icon-btn'}
      title={props.title}
      aria-label={props.label}
      aria-pressed={props.pressed}
      onClick={props.onClick}
    >
      <Icon name={props.icon} size={14} />
      <span>{props.label}</span>
    </button>
  )
}

export function TimelineHead(props: TimelineHeadProps) {
  return (
    <div className="ed-tl-head">
      <div className="ed-tl-controls">
        <IconButton
          label="预览轴"
          title="预览轴开关（Shift+P）：开启后鼠标滑到哪，预览就显示哪一帧"
          icon={props.previewEnabled ? 'eye' : 'eye-off'}
          pressed={props.previewEnabled}
          onClick={props.onTogglePreview}
        />
        <IconButton
          label="吸附"
          title="吸附开关（N；按住 Alt 临时关闭）"
          icon="grid"
          pressed={props.snapEnabled}
          onClick={props.onToggleSnap}
        />
        <TimelineShortcutsHelp />
        <ZoomSlider
          zoom={props.zoom}
          minZoom={props.minZoom}
          maxZoom={props.maxZoom}
          onZoomTo={props.onZoomTo}
          onFit={props.onFit}
        />
        {props.canOperate && (
          <button type="button" className="ed-tl-split" disabled={!props.canSplit}
            title="在播放头（或预览轴）拆分选中的空镜" onClick={props.onSplit}>
            <Icon name="scissors" size={13} />
            拆分
          </button>
        )}
        <button type="button" className="ed-tl-undo" disabled={!props.canUndo}
          title="撤销（Ctrl+Z）" aria-label="撤销" onClick={props.onUndo}>
          <Icon name="undo" size={14} />
        </button>
        <button type="button" className="ed-tl-redo" disabled={!props.canRedo}
          title="重做（Ctrl+Y）" aria-label="重做" onClick={props.onRedo}>
          <Icon name="redo" size={14} />
        </button>
      </div>
    </div>
  )
}
