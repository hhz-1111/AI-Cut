/** 时间轴的数据与几何：空镜块、字幕块、帧/像素/百分比换算、吸附目标。 */

import type { SubtitleLine } from '../../api/types'
import { playsAnimation } from '../../lib/textAnimation'
import type { SegmentView } from './editorModel'

export interface StripBlock {
  key: string
  segmentIndex: number
  startFrame: number
  endFrame: number
  startSec: number
  endSec: number
  thumb?: string
  kept: boolean
  /** 素材 id；保留原片时是源片 id。预览轴悬停缩略图要用。 */
  assetId: string
  /** 素材从第几帧开始放（缩略图按这个算）。 */
  srcInFrame: number
  /** 块上直接显示，省得再查 SegmentView。 */
  filename: string
  categoryShort: string
  missingAsset: boolean
  loopCount: number
}

/** 比这还窄的区间在轨道上点不着，画出来只会变成一条线，直接不画。 */
const MIN_BLOCK_SEC = 0.02

export function buildStripBlocks(segments: SegmentView[]): StripBlock[] {
  return segments
    .filter((segment) => segment.endFrame - segment.startFrame > 0)
    .filter((segment) => segment.endSec - segment.startSec >= MIN_BLOCK_SEC)
    .map((segment) => ({
      key: `broll-${segment.index}`,
      segmentIndex: segment.index,
      startFrame: segment.startFrame,
      endFrame: segment.endFrame,
      startSec: segment.startSec,
      endSec: segment.endSec,
      thumb: segment.thumbUrl,
      kept: segment.kept,
      assetId: segment.kept ? segment.sourceAssetId : segment.assetId,
      srcInFrame: segment.srcInFrame,
      filename: segment.filename,
      categoryShort: segment.categoryShort,
      missingAsset: segment.missingAsset,
      loopCount: segment.loopCount,
    }))
}

export function blockAtFrame(blocks: StripBlock[], frame: number): StripBlock | undefined {
  return blocks.find((block) => frame >= block.startFrame && frame < block.endFrame)
}

/** 兼容旧调用；内部按秒找块。 */
export function blockAtSec(blocks: StripBlock[], sec: number): StripBlock | undefined {
  return blocks.find((block) => sec >= block.startSec && sec < block.endSec)
}

export function percentOf(value: number, total: number): number {
  const safe = Math.max(total, 0.001)
  return Math.min(Math.max((value / safe) * 100, 0), 100)
}

export function percentOfFrame(frame: number, durationFrames: number): number {
  return percentOf(frame, durationFrames)
}

export function ratioAt(clientX: number, rect: DOMRect | null): number {
  if (!rect || rect.width <= 0) return 0
  return Math.min(Math.max((clientX - rect.left) / rect.width, 0), 1)
}

export function secAtRatio(ratio: number, totalSec: number): number {
  return ratio * totalSec
}

export function frameAtRatio(ratio: number, durationFrames: number): number {
  return Math.round(ratio * Math.max(durationFrames, 0))
}

/** 字幕轨上的一个块：和空镜块共用百分比几何，另外带帧号给「点块定位」用。 */
export interface SubtitleStripBlock {
  key: string
  startFrame: number
  endFrame: number
  startSec: number
  endSec: number
  text: string
  /** 这条字幕绑了字幕动画（时间轴上打个小标记，一眼能看出来） */
  animated: boolean
  /** 这条字幕套了花字 */
  huazi: boolean
}

export function buildSubtitleBlocks(
  lines: SubtitleLine[],
  fps: number,
): SubtitleStripBlock[] {
  return lines
    .filter((line) => line.end_frame > line.start_frame)
    .map((line) => ({
      key: line.id,
      startFrame: line.start_frame,
      endFrame: line.end_frame,
      startSec: line.start_frame / fps,
      endSec: line.end_frame / fps,
      text: line.text.trim(),
      animated: playsAnimation(line.animation),
      huazi: Boolean(line.huazi),
    }))
}

export interface SnapTarget {
  frame: number
  label: string
  /** 这条目标属于哪条空镜/字幕；拖动时只排除自己的边，不误伤同帧的邻居。 */
  owner?: string
}

export interface SnapHit {
  frame: number
  hit: boolean
  label: string
}

/** 把帧号吸到最近的目标；阈值按屏幕像素换算成帧，缩放后手感一致。 */
export function snapFrameTo(
  frame: number,
  targets: SnapTarget[],
  thresholdFrames: number,
): SnapHit {
  let best: SnapHit = { frame, hit: false, label: '' }
  let bestDistance = Math.max(0, thresholdFrames) + 1
  for (const target of targets) {
    const distance = Math.abs(target.frame - frame)
    if (distance > thresholdFrames || distance >= bestDistance) continue
    best = { frame: target.frame, hit: true, label: target.label }
    bestDistance = distance
  }
  return best
}

/** 播放头/拖动边用的吸附目标：空镜边 + 字幕边 + 片头片尾。 */
export function snapTargetsOf(
  blocks: StripBlock[],
  subtitles: SubtitleStripBlock[],
): SnapTarget[] {
  const targets: SnapTarget[] = [{ frame: 0, label: '片头' }]
  for (const block of blocks) {
    targets.push({ frame: block.startFrame, label: `第 ${block.segmentIndex + 1} 段头`,
                   owner: block.key })
    targets.push({ frame: block.endFrame, label: `第 ${block.segmentIndex + 1} 段尾`,
                   owner: block.key })
  }
  for (const line of subtitles) {
    targets.push({ frame: line.startFrame, label: '字幕头', owner: `sub-${line.key}` })
    targets.push({ frame: line.endFrame, label: '字幕尾', owner: `sub-${line.key}` })
  }
  return targets
}
