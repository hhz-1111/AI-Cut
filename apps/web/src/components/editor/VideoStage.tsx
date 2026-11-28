/**
 * 编辑器顶部的预览区：左边只有一个「成片预览」手机（唯一主播放器），右边是段信息。
 * 以前还并排原片/新素材两个手机，同一个源片被两路解码，卡顿；现在只留成片预览。
 */

import type { SubtitleHighlight, SubtitleStyleSpec, TextAnimationSpec } from '../../api/types'
import type { PreviewTexture } from '../../api/clientSubtitles'
import type { PreviewEffect } from '../../api/typesEffect'
import type { PreviewHuazi } from '../../api/typesHuazi'
import { formatTimecode } from '../../lib/format'
import { chipClassOf, type SegmentView } from './editorModel'
import { CompositePhone, type CompositePreview } from './CompositePhone'
import type { FilmPlayback } from './useFilmPlayback'
import { Icon } from '../ui/Icon'

export interface VideoStageProps {
  segment: SegmentView | null
  segmentCount: number
  sourceAsset: string
  /** 成片预览手机和时间轴共用同一路播放。 */
  film: FilmPlayback
  /** 成片预览：按播放头合出的最终画面（新素材 + 字幕 / 原片保留 / 原片画面）。 */
  composite: CompositePreview | null
  /** 这条片子用到的全部 b-roll 素材：预览只预取当前 + 下一条，双缓冲。 */
  brollAssets?: string[]
  /** 全部段（含保留原片）：预览边界按它 + 源片真实时间判，不跟 React 的 30Hz 走。 */
  segments?: SegmentView[]
  subtitleStyle: SubtitleStyleSpec
  /** 当前这条字幕绑的动画（DOM 兜底预览用；正常由 JASSUB 画）。 */
  subtitleLineAnimation?: TextAnimationSpec | null
  /** 数字人工程：整轨预览新字幕；智能换空镜为 false，行为保持不变。 */
  digitalTrack?: boolean
  /** 数字人整轨字幕：当前显示帧下的这一行。 */
  trackSubtitle?: string
  trackStartFrame?: number
  trackEndFrame?: number
  trackAnimation?: TextAnimationSpec | null
  trackHighlights?: SubtitleHighlight[]
  subtitleFps: number
  /** 后端按草稿生成的 ASS（JASSUB 预览）；null = 退回 DOM 预览。 */
  subtitleAss: string | null
  /** 金粉/冰雪的粒子贴图位置（预览里按时间换帧叠上去）。 */
  subtitleTextures?: PreviewTexture[]
  /** 花字行的整画布 PNG（这些行不在 ASS 里，靠这层显示）。 */
  subtitleHuazi?: PreviewHuazi[]
  /** 整行特效行（金粉/冰雪）的烘焙帧序列（这些行不在 ASS 里，靠这层显示）。 */
  subtitleEffects?: PreviewEffect[]
  /** 还有整行特效在后台烘（成片预览右上角提示「动画生成中…」）。 */
  subtitleEffectsPending?: boolean
  /** 工程画布尺寸（贴图坐标是画布像素）。 */
  subtitleCanvas?: { w: number; h: number }
  /** 预览轴悬停帧（秒）；null = 跟播放头。只影响显示，不动播放头。 */
  previewSec?: number | null
  /** 成片预览当前时刻（整条时间轴上的秒数）。 */
  subtitleTimeSec: number
  subtitlePlaying: boolean
  /** 播放中读视频真实 currentTime（JASSUB 逐帧重画用）。 */
  subtitleLiveTime?: () => number | null
}

function originLabel(segment: SegmentView): string {
  if (segment.kept) return '保留原空镜'
  if (segment.origin === 'merged') return '已合并'
  if (segment.origin === 'adjusted') return '已调整'
  return ''
}

function paragraphOf(segment: SegmentView): string {
  if (segment.kept) return '这一段保留原空镜，成片里还是原片画面，新字幕不会盖上来。'
  if (segment.missingAsset) return '这一段是手动拖出来的区间，右边选一条素材就会覆盖原片画面。'
  const scene = segment.scene || '原片这一段的画面没有描述'
  return `原片画面：${scene}。成片预览里是最终画面；在右侧素材面板可以换素材。`
}

function StageTags({ segment, segmentCount }: { segment: SegmentView; segmentCount: number }) {
  const category = segment.category || segment.categoryShort
  return (
    <div className="ed-tag-row">
      <span className="chip chip-dark">
        第 {segment.index + 1} 段 / 共 {segmentCount} 段
      </span>
      {originLabel(segment) && (
        <span className="chip ed-status">{originLabel(segment)}</span>
      )}
      {segment.lines !== null && (
        <span className="chip chip-dark" title="这一段几句">
          {segment.lines} 句
        </span>
      )}
      {category && !segment.kept && (
        <span className={`chip ${chipClassOf(segment.index)}`}>{category}</span>
      )}
      <span className="chip chip-dark">
        {formatTimecode(segment.startSec)} – {formatTimecode(segment.endSec)}
      </span>
    </div>
  )
}

function StageInfo(props: { segment: SegmentView; segmentCount: number }) {
  const { segment, segmentCount } = props
  const category = segment.category || segment.categoryShort
  const title = segment.kept
    ? '这一段保留原空镜'
    : segment.missingAsset
      ? '这一段还没选素材'
      : category
        ? `这一段换成「${category}」类素材`
        : '这一段当前用的素材'
  return (
    <div className="ed-stage-info">
      <StageTags segment={segment} segmentCount={segmentCount} />
      <h3>{title}</h3>
      {segment.script && !segment.kept && <p className="ed-script">“{segment.script}”</p>}
      <p>{paragraphOf(segment)}</p>
      <div className="ed-stage-controls">
        <span className="ed-sc-time">
          {formatTimecode(segment.startSec)} / {formatTimecode(segment.endSec)}
        </span>
        {segment.loopCount > 1 && !segment.kept && (
          <span className="warn-chip">
            <Icon name="warning" />
            这条素材偏短，会循环 {segment.loopCount} 次
          </span>
        )}
      </div>
    </div>
  )
}

export function VideoStage(props: VideoStageProps) {
  const {
    segment, segmentCount, sourceAsset, film, composite, brollAssets, segments, subtitleStyle,
    subtitleLineAnimation, subtitleFps, subtitleAss, subtitleTextures,
    subtitleHuazi, subtitleEffects, subtitleEffectsPending, subtitleCanvas,
    subtitleTimeSec, subtitlePlaying, subtitleLiveTime, previewSec,
    digitalTrack = false, trackSubtitle, trackStartFrame, trackEndFrame, trackAnimation,
    trackHighlights,
  } = props
  return (
    <div className="ed-stage">
      <CompositePhone
        sourceAsset={sourceAsset}
        film={film}
        composite={composite}
        brollAssets={brollAssets}
        segments={segments}
        subtitleStyle={subtitleStyle}
        subtitleLineAnimation={subtitleLineAnimation}
        digitalTrack={digitalTrack}
        trackSubtitle={trackSubtitle}
        trackStartFrame={trackStartFrame}
        trackEndFrame={trackEndFrame}
        trackAnimation={trackAnimation}
        trackHighlights={trackHighlights}
        fps={subtitleFps}
        subtitleAss={subtitleAss}
        subtitleTextures={subtitleTextures}
        subtitleHuazi={subtitleHuazi}
        subtitleEffects={subtitleEffects}
        subtitleEffectsPending={subtitleEffectsPending}
        subtitleCanvas={subtitleCanvas}
        subtitleTimeSec={subtitleTimeSec}
        subtitlePlaying={subtitlePlaying}
        subtitleLiveTime={subtitleLiveTime}
        previewSec={previewSec}
      />
      {segment ? (
        <StageInfo segment={segment} segmentCount={segmentCount} />
      ) : digitalTrack ? null : (
        <div className="ed-stage-info">
          <h3>还没有空镜区间</h3>
          <p>现在可以先播放整片找位置；在空镜轨空白处右键「新建空镜区间」，选好素材后这里就是成片画面。</p>
        </div>
      )}
    </div>
  )
}
