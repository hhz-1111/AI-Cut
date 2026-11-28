/**
 * 字幕草稿的"写操作"：改文字、改样式、给某一条绑动画/花字。
 *
 * 抽出来是因为每个操作都是同一套动作（先压撤销栈，再改草稿），
 * 而且 `useSubtitleDraft` 本来就快超 300 行了（AGENTS §2.2）。
 * 这里是纯函数工厂，不做校验也不碰网络 —— 撤销栈和 setState 由调用方传进来。
 */

import type { SubtitleLine, SubtitleStyleSpec, TextAnimationSpec } from '../../api/types'
import { DEFAULT_SUBTITLE_STYLE, normalizeSubtitleStyle } from '../../lib/subtitleStyle'
import { normalizeAnimation } from '../../lib/textAnimation'
import { setLineText } from './subtitleModel'

type PushHistory = () => void
type LinesSetter = (update: (prev: SubtitleLine[]) => SubtitleLine[]) => void
type StyleSetter = (update: (prev: SubtitleStyleSpec) => SubtitleStyleSpec) => void

export interface DraftEdits {
  changeText: (lineId: string, text: string) => void
  /** 全局样式写入口：勾了「应用到所有」才走这里（会顺手清各行手调标记，见 applyStyleToAll）。 */
  updateStyle: (patch: Partial<SubtitleStyleSpec>) => void
  /** 把补丁写进全局样式，并清掉所有行的 style_override._manual。 */
  applyStyleToAll: (patch: Partial<SubtitleStyleSpec>) => void
  /** 全局样式恢复默认，同样清掉所有行的 style_override._manual。 */
  resetStyle: () => void
  updateLineAnimation: (lineId: string, patch: Partial<TextAnimationSpec>) => void
  clearLineAnimation: (lineId: string) => void
  /** 给某一条绑花字（样式 id 见 config/huazi_styles.json）。 */
  updateLineHuazi: (lineId: string, styleId: string) => void
  clearLineHuazi: (lineId: string) => void
  updateLineHighlights: (lineId: string, highlights: SubtitleLine['highlight']) => void
  /** 只改这一行的描边/颜色（写进 style_override，别的行不受影响）。 */
  updateLineStyle: (lineId: string, patch: Record<string, unknown>) => void
}

export function makeDraftEdits(
  pushHistory: PushHistory,
  setLines: LinesSetter,
  setStyle: StyleSetter,
): DraftEdits {
  const changeText = (lineId: string, text: string) => {
    pushHistory()
    setLines((prev) => setLineText(prev, lineId, text))
  }

  /**
   * 「应用到所有」：全局样式换成 patch，同时把每行的 `_manual` 手调标记清掉。
   *
   * 为什么要清：出片/预览是按行算样式的，`_manual` 一行在，就继续用自己 override 里的
   * 颜色/描边，全局样式改了它也不动 —— 勾着「应用到所有」却只变一部分，和文案对不上。
   * 「只改这一行」走 updateLineStyle，根本不进这个函数，所以不会被误清。
   */
  const applyStyleToAll = (patch: Partial<SubtitleStyleSpec>) => {
    pushHistory()
    setStyle((prev) => normalizeSubtitleStyle({ ...prev, ...patch }))
    setLines((prev) => prev.map(dropManual))
  }

  // 面板里改样式只走这一个入口（SubtitleStylePanel 只在勾了「应用到所有」时调 onChange）；
  // 「恢复默认」是另一条全局写入口，见下面的 resetStyle。
  const updateStyle = applyStyleToAll

  // 「恢复默认」本质是「把全局样式恢复默认」，所以和 applyStyleToAll 一样要清各行手调标记：
  // 只改全局不清标记的话，逐行手调过的字幕还按自己的 override 显示，看起来像"点了没反应"。
  const resetStyle = () => {
    pushHistory()
    setStyle(() => ({ ...DEFAULT_SUBTITLE_STYLE }))
    setLines((prev) => prev.map(dropManual))
  }

  /** 改某一条字幕的动画（只有这一条动，别的字幕不受影响）。 */
  const updateLineAnimation = (lineId: string, patch: Partial<TextAnimationSpec>) => {
    pushHistory()
    setLines((prev) => prev.map((line) => line.id === lineId
      ? { ...line, animation: normalizeAnimation({ ...(line.animation ?? {}), ...patch }) }
      : line))
  }

  const clearLineAnimation = (lineId: string) => {
    pushHistory()
    setLines((prev) => prev.map((line) => withoutField(line, lineId, 'animation')))
  }

  const updateLineHuazi = (lineId: string, styleId: string) => {
    pushHistory()
    setLines((prev) => prev.map((line) => line.id === lineId
      ? { ...line, huazi: { style: styleId } }
      : line))
  }

  const clearLineHuazi = (lineId: string) => {
    pushHistory()
    setLines((prev) => prev.map((line) => withoutField(line, lineId, 'huazi')))
  }

  const updateLineHighlights = (lineId: string, highlights: SubtitleLine['highlight']) => {
    pushHistory()
    setLines((prev) => prev.map((line) => line.id === lineId
      ? { ...line, highlight: highlights ?? [] }
      : line))
  }

  const updateLineStyle = (lineId: string, patch: Record<string, unknown>) => {
    pushHistory()
    setLines((prev) => prev.map((line) => line.id === lineId
      ? { ...line, style_override: mergeOverride(line.style_override, patch) }
      : line))
  }

  return {
    changeText, updateStyle, applyStyleToAll, resetStyle,
    updateLineAnimation, clearLineAnimation, updateLineHuazi, clearLineHuazi,
    updateLineHighlights, updateLineStyle,
  }
}

/** 去掉一行的手调标记；override 里只剩标记时整个字段置 null（别留个空对象）。 */
function dropManual(line: SubtitleLine): SubtitleLine {
  const override = line.style_override
  if (!override || !override._manual) return line
  const next = { ...override }
  delete next._manual
  return { ...line, style_override: Object.keys(next).length > 0 ? next : null }
}

/** 并进这一行的 style_override；空值表示删掉这个字段。 */
function mergeOverride(current: Record<string, unknown> | null | undefined,
                       patch: Record<string, unknown>): Record<string, unknown> | null {
  const next: Record<string, unknown> = { ...(current ?? {}) }
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === undefined || value === '') delete next[key]
    else next[key] = value
  }
  // 打标记：预览里只隐藏"量测出来的"逐行样式，用户手调的必须看得见
  if (Object.keys(patch).length > 0) {
    next._manual = true
  }
  return Object.keys(next).length > 0 ? next : null
}

/** 删掉某一行上的一个可选字段（缓存键要保持"没写"的干净状态，不能留 undefined）。 */
function withoutField(line: SubtitleLine, lineId: string, field: 'animation' | 'huazi'): SubtitleLine {
  if (line.id !== lineId) return line
  const next = { ...line }
  delete next[field]
  return next
}
