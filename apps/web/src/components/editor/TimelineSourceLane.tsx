/** 时间轴「原片」轨：整条连续缩略图 + 空镜替换范围提示 + 剪辑切点标记。只负责看画面和定位播放头。 */

import type { Clip } from '../../api/typesClips'
import { Filmstrip } from './Filmstrip'
import type { ClipMap } from './useFilmPlayback'
import { percentOfFrame, type StripBlock } from './stripModel'

export interface TimelineSourceLaneProps {
  blocks: StripBlock[]
  sourceAsset: string
  durationFrames: number
  fps: number
  heightPx: number
  aspect: number
  activeIndex: number
  /** 已经点选（右侧面板在编辑）的那一段。 */
  selectedIndex: number
  /** 成片片段表：有切点时缩略图按 clips 取源片帧，切点画白线。 */
  clips?: Clip[]
  clipMap?: ClipMap | null
  /** 片子那一截的像素宽：缩略图/标记只铺到片尾，右边留给"片尾之后的空白时间轴"。 */
  filmWidthPx?: number
}

function RangeMark({ block, durationFrames, active }: {
  block: StripBlock
  durationFrames: number
  active: boolean
}) {
  const classes = ['ed-src-mark']
  if (block.kept) classes.push('kept')
  if (active) classes.push('active')
  return (
    <span
      className={classes.join(' ')}
      style={{
        left: `${percentOfFrame(block.startFrame, durationFrames)}%`,
        width: `${percentOfFrame(block.endFrame - block.startFrame, durationFrames)}%`,
      }}
    />
  )
}

export function TimelineSourceLane(props: TimelineSourceLaneProps) {
  const {
    blocks, sourceAsset, durationFrames, fps, heightPx, aspect, activeIndex, selectedIndex,
  } = props
  const clips = props.clips ?? []
  // 轨道自己的底色铺满整幅画布；里面这些"片子内容"只占片尾之前那一截
  const filmRegion = props.filmWidthPx
    ? { position: 'absolute' as const, top: 0, bottom: 0, left: 0, width: props.filmWidthPx }
    : { position: 'absolute' as const, inset: 0 }
  return (
    <div className="ed-tl-lane source" data-lane="source" style={{ height: 'var(--tl-source-h)' }}>
      <div style={filmRegion}>
        <Filmstrip
          assetId={sourceAsset}
          totalSec={fps > 0 ? durationFrames / fps : 0}
          laneHeightPx={heightPx}
          aspect={aspect}
          clipMap={props.clipMap ?? null}
        />
        <div className="ed-src-marks">
          {blocks.map((block) => (
            <RangeMark
              key={block.key}
              block={block}
              durationFrames={durationFrames}
              active={block.segmentIndex === activeIndex || block.segmentIndex === selectedIndex}
            />
          ))}
        </div>
        {clips.length > 1 && (
          <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
            {clips.slice(0, -1).map((clip) => (
              <span
                key={clip.timeline_end}
                title={`剪辑切点：成片第 ${clip.timeline_end} 帧`}
                style={{
                  position: 'absolute', top: 0, bottom: 0, width: 2,
                  left: `${percentOfFrame(clip.timeline_end, durationFrames)}%`,
                  background: 'var(--ink)', opacity: 0.75,
                }}
              />
            ))}
          </div>
        )}
      </div>
      <span className="ed-tl-lane-tag">原片</span>
    </div>
  )
}
