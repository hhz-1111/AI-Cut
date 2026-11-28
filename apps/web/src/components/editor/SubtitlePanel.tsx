import { useState } from 'react'
import type { SubtitleLine, SubtitleStyleSpec, TextAnimationSpec } from '../../api/types'
import { playsAnimation, presetOf } from '../../lib/textAnimation'
import type { BusyKind, EditorMode } from './editorModel'
import { SubtitleAnimationPanel } from './SubtitleAnimationPanel'
import { SubtitleHuaziPanel } from './SubtitleHuaziPanel'
import { SubtitlePages, type SubtitlePage } from './SubtitlePages'
import { SubtitleRow } from './SubtitleRow'
import { previewFrameOf } from './subtitleModel'

import { SubtitleStylePanel } from './SubtitleStylePanel'
import { applyHighlight, applyPreset, applyRangeHuazi, clearRange } from './subtitleHighlights'
import type { SubtitlePreset } from '../../lib/subtitlePresets'
import type { TextRange } from './SubtitleTextEditor'
import { useAnimationCatalog } from './useAnimationCatalog'
import { Icon } from '../ui/Icon'

/** 空镜区间：半开区间 [startFrame, endFrame)，首尾相接不算重叠。 */
export interface BrollRange {
  startFrame: number
  endFrame: number
}

export interface SubtitlePanelProps {
  mode: EditorMode
  lines: SubtitleLine[]
  fps: number
  burnIn: boolean
  style: SubtitleStyleSpec
  /** 点中的那条字幕（字幕动画按这一条绑）。 */
  selectedLineId: string | null
  /** 时间轴框选出来的多条字幕（未传/空 = 单条选择，保持原行为）。 */
  selectedLineIds?: string[]
  onSelectLine: (lineId: string | null) => void
  dirty: boolean
  editedCount: number
  busy: BusyKind
  playheadFrame: number
  canUndo: boolean
  canRedo: boolean
  onUndo: () => void
  onRedo: () => void
  onToggleBurnIn: () => void
  onStyleChange: (patch: Partial<SubtitleStyleSpec>) => void
  onStyleReset: () => void
  /** 给选中那条字幕绑动画；不动别的字幕。 */
  onLineAnimationChange: (lineId: string, patch: Partial<TextAnimationSpec>) => void
  onLineAnimationClear: (lineId: string) => void
  /** 给选中那条字幕套/取消花字。 */
  onLineHuaziChange: (lineId: string, styleId: string) => void
  onLineHuaziClear: (lineId: string) => void
  /** 给一条字幕的选中字改颜色/描边；range 为空表示清掉该行逐字样式。 */
  onLineHighlightsChange: (lineId: string, highlights: SubtitleLine['highlight']) => void
  /** 只改这一行的描边/颜色，写进 style_override。 */
  onLineStyleChange: (lineId: string, patch: Record<string, unknown>) => void
  onTextChange: (lineId: string, text: string) => void
  onNudge: (lineId: string, deltaSec: number) => void
  onSeek: (frame: number) => void
  onAdd: (frame: number) => void
  onSplitAtCursor: (lineId: string, ratio: number) => void
  onMergePrev: (lineId: string) => void
  onDelete: (lineId: string) => void
  onSave: () => void
  /** 用原片文案重建替换段字幕（会覆盖手动改过的文字）。 */
  onRebuild: () => void
  rebuilding: boolean
  /** 数字人工程：字幕按文案整轨生成，面板标题换「整轨字幕」且不能按原片重建。 */
  digitalTrack?: boolean
  /**
   * 空镜区间（要烧字幕的范围）。给了就只显示和这些区间有重叠的字幕行；
   * 只影响显示，不删数据。时间轴选中的行即使不重叠也会列出来（单独标记），免得选中被抢。
   */
  brollRanges?: BrollRange[]
}

type SubtitleHeadProps = Pick<
  SubtitlePanelProps,
  | 'burnIn' | 'busy' | 'playheadFrame' | 'rebuilding' | 'digitalTrack'
  | 'onAdd' | 'onToggleBurnIn'
> & { onAskRebuild: () => void }

function SubtitleHeadActions(props: SubtitleHeadProps) {
  const disabled = props.busy !== ''
  return (
    <div className="ed-sub-head-actions">
      <button type="button" className="btn btn-sm" disabled={disabled}
        onClick={() => props.onAdd(props.playheadFrame)}>
        <Icon name="plus" size={13} />
        新增字幕
      </button>
      {!props.digitalTrack && (
        <button
          type="button"
          className="btn btn-sm"
          disabled={disabled || props.rebuilding}
          title="用原片文案重新生成替换段字幕，会覆盖手动改过的文字"
          onClick={props.onAskRebuild}
        >
          <Icon name="refresh" size={13} />
          {props.rebuilding ? '重建中…' : '按原片重建字幕'}
        </button>
      )}
      <button type="button" className={props.burnIn ? 'ed-switch on' : 'ed-switch'}
        role="switch" aria-checked={props.burnIn} aria-label="烧录字幕" onClick={props.onToggleBurnIn} />
    </div>
  )
}

function SubtitleHead(props: SubtitleHeadProps) {
  return (
    <div className="ed-sub-head">
      <div className="ed-sub-title">
        <strong>{props.digitalTrack ? '整轨字幕' : '替换段字幕'}</strong>
      </div>
      <SubtitleHeadActions {...props} />
    </div>
  )
}

export { SubtitlePages, type SubtitlePage } from './SubtitlePages'
function emptyText(mode: EditorMode, busy: BusyKind): string {
  if (busy === 'generate') return '正在生成替换段字幕…'
  if (mode === 'plan') {
    return '还没有替换段字幕。点「新增字幕」在播放头加一条，换空镜时也会自动生成。'
  }
  return '这条片子还没有替换段字幕。点「新增字幕」在播放头加一条。'
}

/** 半开区间判交：字幕行和空镜区间有交叠，才算这条字幕要烧在空镜上。 */
function linesInBroll(lines: SubtitleLine[], ranges: BrollRange[]): SubtitleLine[] {
  return lines.filter((line) => ranges.some((range) =>
    line.start_frame < range.endFrame && range.startFrame < line.end_frame))
}

/** 数字人工程整轨都烧，不过滤；没给区间的老调用也照旧显示全部。
 *  时间轴选中的行即使不在空镜区间里也列出来（单独标记），否则右栏会把它从选中态里抢走。 */
function linesToShow(props: SubtitlePanelProps): SubtitleLine[] {
  const ranges = props.brollRanges
  if (props.digitalTrack || !ranges) return props.lines
  const visible = linesInBroll(props.lines, ranges)
  const selected = props.selectedLineId
    ? props.lines.find((line) => line.id === props.selectedLineId)
    : undefined
  if (!selected || visible.some((line) => line.id === selected.id)) return visible
  return [...visible, selected].sort((left, right) => left.start_frame - right.start_frame)
}

type SubtitleListViewProps = Pick<
  SubtitlePanelProps,
  | 'mode' | 'lines' | 'fps' | 'busy' | 'playheadFrame'
  | 'onTextChange' | 'onNudge' | 'onSeek'
  | 'onSplitAtCursor' | 'onMergePrev' | 'onDelete'
  | 'selectedLineId' | 'selectedLineIds' | 'onSelectLine'
> & {
  /** 列出来但不在空镜区间里的行（时间轴选中的那条）：单独标一下。 */
  outsideBrollIds?: string[]
}

function SubtitleListView(props: SubtitleListViewProps) {
  const { lines, fps, busy, playheadFrame } = props
  const catalog = useAnimationCatalog()
  const labelOf = (line: SubtitleLine): string | undefined => {
    if (!playsAnimation(line.animation)) return undefined
    return presetOf(catalog, line.animation!.preset)?.name
  }
  if (lines.length === 0) {
    return (
      <div className="ed-sub-empty">
        <Icon name="subtitle" size={22} />
        <span>{emptyText(props.mode, props.busy)}</span>
      </div>
    )
  }
  const activeId = lines.find(
    (line) => playheadFrame >= line.start_frame && playheadFrame < line.end_frame,
  )?.id
  const multiIds = props.selectedLineIds ?? []
  return (
    <div className="ed-sub-list">
      {lines.map((line) => (
        <SubtitleRow
          key={line.id}
          line={line}
          fps={fps}
          disabled={busy !== ''}
          active={line.id === activeId}
          selected={line.id === props.selectedLineId || multiIds.includes(line.id)}
          outsideBroll={(props.outsideBrollIds ?? []).includes(line.id)}
          animationLabel={labelOf(line)}
          onSeek={() => {
            props.onSelectLine(line.id)
            props.onSeek(previewFrameOf(line.start_frame, line.end_frame))
          }}
          onTextChange={props.onTextChange}
          onNudge={props.onNudge}
          onSplitAtCursor={props.onSplitAtCursor}
          onMergePrev={props.onMergePrev}
          onDelete={() => props.onDelete(line.id)}
        />
      ))}
    </div>
  )
}

type SubtitleFootProps = Pick<
  SubtitlePanelProps,
  | 'lines' | 'fps' | 'editedCount' | 'dirty' | 'busy'
  | 'canUndo' | 'canRedo' | 'onUndo' | 'onRedo' | 'onSave'
>

function SubtitleFoot(props: SubtitleFootProps) {
  const { dirty, busy, canUndo, canRedo } = props
  return (
    <div className="ed-sub-foot">
      <span className="spacer" />
      <button
        type="button"
        className="btn btn-sm"
        disabled={!canUndo || busy !== ''}
        title="撤销字幕修改（Ctrl+Z）"
        onClick={props.onUndo}
      >
        撤销
      </button>
      <button
        type="button"
        className="btn btn-sm"
        disabled={!canRedo || busy !== ''}
        title="重做字幕修改（Ctrl+Y）"
        onClick={props.onRedo}
      >
        重做
      </button>
      <button
        type="button"
        className={dirty ? 'btn btn-sm btn-primary' : 'btn btn-sm'}
        disabled={!dirty || busy !== ''}
        onClick={props.onSave}
      >
        {busy === 'save' ? '保存中…' : dirty ? '保存字幕' : '已保存'}
      </button>
    </div>
  )
}

export function SubtitlePanel(props: SubtitlePanelProps) {
  const [page, setPage] = useState<SubtitlePage>('list')
  const [confirmRebuild, setConfirmRebuild] = useState(false)
  // 选字状态带上是哪一行的：换行时派生为 null，不用在 effect 里 setState。
  const [rangeState, setRangeState] = useState<
    { lineId: string | null; range: TextRange | null }>({ lineId: null, range: null })
  const selection = rangeState.lineId === props.selectedLineId ? rangeState.range : null
  const setSelection = (range: TextRange | null) => {
    setRangeState({ lineId: props.selectedLineId ?? null, range })
  }
  const visibleLines = linesToShow(props)
  const brollRanges = props.brollRanges
  // 列表里的"空镜区间外"行：只有时间轴选中、被特意列出来的那一条。
  const outsideBrollIds = props.digitalTrack || !brollRanges ? []
    : visibleLines.filter((line) => linesInBroll([line], brollRanges).length === 0)
      .map((line) => line.id)
  const selectedLine = visibleLines.find((line) => line.id === props.selectedLineId) ?? null
  // 时间轴框选（task-36 传入）：数组按字幕顺序，取第一条仍可见的行为样式页代表；
  // 行级样式参数 fan-out 到全部选中行。文字/逐字高亮仍只对代表行，不动别人的字。
  const marqueeIds = (props.selectedLineIds ?? [])
    .filter((id, index, all) => all.indexOf(id) === index)
    .filter((id) => visibleLines.some((line) => line.id === id))
  const multiLineIds = marqueeIds.length > 1 ? marqueeIds : []
  const styleLine = multiLineIds.length > 0
    ? visibleLines.find((line) => line.id === multiLineIds[0]) ?? selectedLine
    : selectedLine
  const presetPatch = (preset: SubtitlePreset) => (
    { color: preset.color, outline_color: preset.outline_color })
  const applyTextPreset = (preset: SubtitlePreset, range: TextRange | null) => {
    if (!styleLine) return
    if (!range) {
      const targets = multiLineIds.length > 0 ? multiLineIds : [styleLine.id]
      for (const lineId of targets) props.onLineStyleChange(lineId, presetPatch(preset))
      return
    }
    props.onLineHighlightsChange(
      styleLine.id, applyPreset(styleLine.highlight ?? [], range, preset))
  }
  const applyRangeStyle = (range: TextRange, patch: Record<string, unknown>) => {
    if (!selectedLine) return
    props.onLineHighlightsChange(selectedLine.id,
      applyHighlight(selectedLine.highlight ?? [], range, patch))
  }
  const clearTextRange = (range: TextRange | null) => {
    if (!selectedLine || !range) return
    props.onLineHighlightsChange(
      selectedLine.id, clearRange(selectedLine.highlight ?? [], range))
  }
  const pickHuazi = (lineId: string, styleId: string, range?: TextRange | null) => {
    if (!range) { props.onLineHuaziChange(lineId, styleId); return }
    const line = props.lines.find((item) => item.id === lineId)
    if (!line) return
    props.onLineHighlightsChange(lineId, applyRangeHuazi(line.highlight ?? [], range, styleId))
  }
  const clearHuazi = (lineId: string, range?: TextRange | null) => {
    if (!range) { props.onLineHuaziClear(lineId); return }
    const line = props.lines.find((item) => item.id === lineId)
    if (!line) return
    props.onLineHighlightsChange(lineId, applyRangeHuazi(line.highlight ?? [], range, ''))
  }
  return (
    <div className="ed-panel-body ed-sub-panel">
      <SubtitleHead {...props} onAskRebuild={() => setConfirmRebuild(true)} />
      {confirmRebuild && !props.digitalTrack && (
        <div className="ed-srt-confirm">
          <span className="ed-srt-confirm-text">
            用原片文案重新生成替换段字幕？会覆盖手动改过的文字。
          </span>
          <button
            type="button"
            className="btn btn-sm"
            disabled={props.busy !== '' || props.rebuilding}
            onClick={() => { setConfirmRebuild(false); props.onRebuild() }}
          >
            确认重建
          </button>
          <button type="button" className="btn btn-sm" onClick={() => setConfirmRebuild(false)}>
            取消
          </button>
        </div>
      )}
      <SubtitlePages page={page} onSwitch={setPage} />
      <div className="ed-sub-view">
        {page === 'list' ? (
          <SubtitleListView {...props} lines={visibleLines}
            outsideBrollIds={outsideBrollIds} />
        ) : page === 'style' ? (
          <SubtitleStylePanel
            style={props.style}
            line={styleLine}
            multiLineIds={multiLineIds}
            busy={props.busy !== ''}
            onChange={props.onStyleChange}
            onTextChange={props.onTextChange}
            selection={selection}
            onSelectionChange={setSelection}
            onRangeStyle={applyRangeStyle}
            onLineStyleChange={props.onLineStyleChange}
            onPreset={applyTextPreset}
            onClearRange={clearTextRange}
            onReset={props.onStyleReset}
          />
        ) : page === 'huazi' ? (
          <SubtitleHuaziPanel
            line={selectedLine}
            busy={props.busy !== ''}
            selection={selection}
            onPick={pickHuazi}
            onClear={clearHuazi}
          />
        ) : (
          <SubtitleAnimationPanel
            key={props.selectedLineId ?? 'none'}
            line={props.lines.find((line) => line.id === props.selectedLineId) ?? null}
            style={props.style}
            fps={props.fps}
            busy={props.busy !== ''}
            onChange={props.onLineAnimationChange}
            onClear={props.onLineAnimationClear}
            onSelectLine={props.onSelectLine}
          />
        )}
      </div>
      <SubtitleFoot {...props} />
      {page === 'list' && (
        <div className="ed-panel-foot">
          <Icon name="info" size={13} />
          <span>
            点一行可定位原片；输入框里按 Enter 在光标处拆分，光标在开头按 Backspace 和上一条合并。
            改完会自动保存，也可以点「保存字幕」立刻保存。
          </span>
        </div>
      )}
    </div>
  )
}
