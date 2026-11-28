/**
 * 字幕动画选择网格：一个圆角方块一个动画，名字在下面，鼠标悬停就自动播样例。
 *
 * 为什么不用下拉：动画是"看效果"才选得准的东西，纯文字列表没法挑（剪映也是这种网格）。
 * 样例用的是和后端同一套关键帧数学（`lib/textAnimation.ts`），只是字号缩到方块里；
 * 金粉/冰雪直接用后端烘好的横条帧图（`preview.png`），不再用旧的 DOM 粒子近似。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type {
  AnimationCatalog, AnimationPolicy, AnimationPreset, SubtitleStyleSpec,
} from '../../api/types'
import { animationPreviewUrl } from '../../api/clientSubtitles'
import { framesOf } from '../../lib/textAnimation'
import { DEFAULT_SUBTITLE_STYLE } from '../../lib/subtitleStyle'
import { AnimatedSubtitlePreview } from './AnimatedSubtitlePreview'

const SAMPLE_TEXT = 'A1A2A3'
/** 样例当成"这一行有 5 秒"，和真实出片夹时长的口径一致。 */
const SAMPLE_LINE_FRAMES = 150
/** 方块里的样例高度（px）：够看清动作，又不至于挤到名字。 */
const TILE_PREVIEW_HEIGHT = 60

export interface SubtitleAnimationGridProps {
  catalog: AnimationCatalog | null
  policy: AnimationPolicy
  style: SubtitleStyleSpec
  fps: number
  /** 当前这条字幕绑的预设 id；空 = 没绑。 */
  value: string
  disabled?: boolean
  onPick: (presetId: string) => void
}

interface TileProps {
  preset: AnimationPreset | null
  catalog: AnimationCatalog | null
  policy: AnimationPolicy
  style: SubtitleStyleSpec
  fps: number
  selected: boolean
  disabled: boolean
  onPick: (presetId: string) => void
}

/**
 * 方块里的样例样式：字号放大，缩到 60px 的方块里才看得清在动什么。
 *
 * 颜色/描边/字体/粗体固定成中性白字黑边：样例是给人挑「怎么动」的，
 * 如果跟着全局样式变，改成白底红边后 11 个格子全红，看起来像动画坏了（用户报告过）。
 */
function tileSampleStyle(style: SubtitleStyleSpec): SubtitleStyleSpec {
  return {
    ...style,
    color: '#FFFFFF',
    outline_color: '#000000',
    bold: true,
    font: DEFAULT_SUBTITLE_STYLE.font,
    size_pct: 24,
    outline_pct: 2.5,
    shadow_pct: 0,
    width_scale: 1,
    letter_spacing_pct: 0,
    box_enabled: false,
    position_x: 0.5,
    position_y: 0.5,
  }
}

interface TileSampleProps {
  preset: AnimationPreset | null
  catalog: AnimationCatalog | null
  style: SubtitleStyleSpec
  fps: number
  frames: number
  stripFrames: number
  tick: number | null
}

/** 格子里的样例画面：特效预设用烘焙预览条，其它预设用关键帧近似。 */
function TileSample(props: TileSampleProps) {
  const { preset, catalog, style, fps, frames, stripFrames, tick } = props
  if (!preset) return <span className="ed-anim-tile-none">无</span>
  if (stripFrames > 0) {
    const index = tick === null ? stripFrames - 1 : Math.min(tick, stripFrames - 1)
    return <EffectPreviewStrip presetId={preset.id} frames={stripFrames} index={index} />
  }
  return (
    <AnimatedSubtitlePreview
      animation={{ preset: preset.id }}
      catalog={catalog}
      style={tileSampleStyle(style)}
      text={SAMPLE_TEXT}
      fps={fps}
      lineFrames={SAMPLE_LINE_FRAMES}
      localFrame={tick ?? frames}
      frameHeightPx={TILE_PREVIEW_HEIGHT}
      motionScale={0.85}
      particleLimit={16}
      centered
    />
  )
}

/** 悬停/focus 时的样例播放：按项目帧率进帧、循环；停手回到末帧。 */
function useTileTicker(preset: AnimationPreset | null, sampleFrames: number,
                       total: number, stepSec: number) {
  const [tick, setTick] = useState<number | null>(null)
  const rafRef = useRef(0)
  const stop = useCallback(() => {
    cancelAnimationFrame(rafRef.current)
    setTick(null)
  }, [])
  const play = useCallback(() => {
    if (!preset || sampleFrames <= 0) return
    cancelAnimationFrame(rafRef.current)
    const start = performance.now()
    const step = () => {
      const elapsed = (performance.now() - start) / 1000
      setTick(Math.floor(elapsed / stepSec) % total)
      rafRef.current = requestAnimationFrame(step)
    }
    rafRef.current = requestAnimationFrame(step)
  }, [preset, sampleFrames, stepSec, total])
  useEffect(() => stop, [stop])
  return { tick, play, stop }
}

/** 一个动画格子：不悬停就显示"播完"的样子，悬停循环播。 */
function AnimationTile(props: TileProps) {
  const { preset, catalog, policy, style, fps, selected, disabled, onPick } = props
  const frames = preset
    ? framesOf({ preset: preset.id }, preset, policy, fps, SAMPLE_LINE_FRAMES)
    : 0
  // 金粉/冰雪有烘焙好的预览条就按帧放；后端还没出图时退回旧近似，别空白
  const previewFrames = preset?.preview_frames ?? 0
  const stripFrames = preset?.effect && previewFrames > 0 ? previewFrames : 0
  const sampleFrames = stripFrames > 0 ? stripFrames : frames
  // 预览条只有十几帧，但要铺满这段动画的真实时长：每格耗时 = 动画时长/格数，
  // 不然十几帧按项目 30fps 播会快到看不清动作
  const stepSec = stripFrames > 0 && frames > 0
    ? frames / fps / stripFrames
    : 1 / fps
  const total = sampleFrames + Math.max(1, Math.round(0.5 / stepSec))
  const { tick, play, stop } = useTileTicker(preset, sampleFrames, total, stepSec)
  return (
    <button
      type="button"
      className={['ed-anim-tile', selected ? 'on' : ''].filter(Boolean).join(' ')}
      data-frames={sampleFrames}
      data-tick={tick ?? -1}
      disabled={disabled}
      title={preset ? `${preset.name}（悬停看效果）` : '不加动画'}
      onMouseEnter={play}
      onMouseLeave={stop}
      onFocus={play}
      onBlur={stop}
      onClick={() => onPick(preset ? preset.id : 'none')}
    >
      <span className="ed-anim-tile-view">
        <TileSample preset={preset} catalog={catalog} style={style} fps={fps}
          frames={frames} stripFrames={stripFrames} tick={tick} />
      </span>
      <span className="ed-anim-tile-name">{preset ? preset.name : '无'}</span>
    </button>
  )
}

interface EffectPreviewStripProps {
  presetId: string
  frames: number
  index: number
}

/**
 * 金粉/冰雪的卡片样例：一张「N 帧横排、每帧 120×120」的透明条图，
 * 用 overflow hidden 的方框 + 横移显示其中一帧（和出片是同一批烘焙图）。
 */
function EffectPreviewStrip(props: EffectPreviewStripProps) {
  const { presetId, frames, index } = props
  return (
    <span className="ed-anim-strip">
      <span className="ed-anim-strip-frame">
        <img
          src={animationPreviewUrl(presetId)}
          alt=""
          draggable={false}
          style={{
            width: `${frames * 100}%`,
            transform: `translateX(-${(index / frames) * 100}%)`,
          }}
        />
      </span>
    </span>
  )
}

export function SubtitleAnimationGrid(props: SubtitleAnimationGridProps) {
  const { catalog, policy, style, fps, value, disabled, onPick } = props
  const presets = catalog?.presets ?? []
  return (
    <div className="ed-anim-grid" role="group" aria-label="字幕动画">
      <AnimationTile
        preset={null}
        catalog={catalog}
        policy={policy}
        style={style}
        fps={fps}
        selected={value === 'none' || !value}
        disabled={Boolean(disabled)}
        onPick={onPick}
      />
      {presets.map((preset) => (
        <AnimationTile
          key={preset.id}
          preset={preset}
          catalog={catalog}
          policy={policy}
          style={style}
          fps={fps}
          selected={value === preset.id}
          disabled={Boolean(disabled)}
          onPick={onPick}
        />
      ))}
    </div>
  )
}
