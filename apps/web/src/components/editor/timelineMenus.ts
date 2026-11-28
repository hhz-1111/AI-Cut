/** 时间轴右键菜单的条目构造：空镜块菜单、原片轨菜单。
 *  从 TimelineStrip 抽出来（那个文件已经顶到 450 行上限），这里只拼菜单数据、不碰手势/DOM。
 */

import type { TimelineMenuItem } from './TimelineContextMenu'

/** 空镜块右键：换素材 / 保留 / 恢复 AI / 识别字幕 / 拆分 / 合并 / 删除。 */
export interface BrollMenuArgs {
  index: number
  kept: boolean
  /** 这一段有没有素材（保留原片的块不算）。 */
  hasAsset: boolean
  /** 有源片、非数字人、可编辑时才让点「识别字幕」。 */
  canDetect: boolean
  /** 保存/写回中不允许重选时段。 */
  canReselect: boolean
  /** 正在识别这一段：菜单项显示"识别中…"并置灰。 */
  detecting: boolean
  playheadFrame: number
  onChooseMaterial: (index: number) => void
  onKeep: (index: number) => void
  onUnkeep: (index: number) => void
  onRestore: (index: number) => void
  onSplitAtPlayhead: (index: number, frame: number) => void
  onMerge: (index: number) => void
  onDelete: (index: number) => void
  onDetectSubtitles: (index: number) => void
  onReselectRange: (index: number) => void
}

export function brollMenuItems(args: BrollMenuArgs): TimelineMenuItem[] {
  const detect: TimelineMenuItem = {
    label: args.detecting ? '识别中…' : '识别字幕',
    disabled: !args.canDetect || args.kept || args.detecting,
    onSelect: () => args.onDetectSubtitles(args.index),
  }
  // v1「重选时段」：只改素材入点，区间/字幕不动。
  const reselect: TimelineMenuItem = {
    label: '重选时段',
    disabled: args.kept || !args.hasAsset || !args.canReselect,
    onSelect: () => args.onReselectRange(args.index),
  }
  if (args.kept) {
    return [
      { label: '恢复替换', onSelect: () => args.onUnkeep(args.index) },
      { label: '换素材', onSelect: () => args.onChooseMaterial(args.index) },
      detect,
      reselect,
    ]
  }
  return [
    { label: '换素材', onSelect: () => args.onChooseMaterial(args.index) },
    reselect,
    detect,
    { label: '保留原片', onSelect: () => args.onKeep(args.index) },
    { label: '恢复 AI', onSelect: () => args.onRestore(args.index) },
    { label: '在播放头拆分', onSelect: () => args.onSplitAtPlayhead(args.index, args.playheadFrame) },
    { label: '合并下一段', onSelect: () => args.onMerge(args.index) },
    { label: '删除这一段', danger: true, onSelect: () => args.onDelete(args.index) },
  ]
}

/** 原片轨右键：剪掉播放头左边/右边，或删掉框选的原片范围。 */
export interface SourceMenuArgs {
  playheadFrame: number
  range: { startFrame: number; endFrame: number } | null
  onTrimSource: (side: 'head' | 'tail', frame: number) => void
  onDeleteRange: (startFrame: number, endFrame: number) => void
}

export function sourceMenuItems(args: SourceMenuArgs): TimelineMenuItem[] {
  const items: TimelineMenuItem[] = [
    { label: '剪掉播放头左边（成片变短）', onSelect: () => args.onTrimSource('head', args.playheadFrame) },
    { label: '剪掉播放头右边（成片变短）', onSelect: () => args.onTrimSource('tail', args.playheadFrame) },
  ]
  if (args.range) {
    items.push({
      label: `删除框选的这段原片（${args.range.startFrame}–${args.range.endFrame} 帧）`,
      danger: true,
      onSelect: () => args.onDeleteRange(args.range!.startFrame, args.range!.endFrame),
    })
  }
  return items
}
