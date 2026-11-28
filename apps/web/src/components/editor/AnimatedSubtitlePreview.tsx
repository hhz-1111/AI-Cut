/**
 * 带动画的字幕预览：给「成片预览」和动画面板的样例共用。
 *
 * 两种画法：
 *   - 整句动画（8 个预设）：在手机上叠原来那层精确字幕（SVG 描边），外面套一层
 *     位移/缩放/透明/裁切 —— 静态观感不降级，动起来也对。
 *   - 逐字动画（波浪弹入、跃进）：每个字一个 span，各自按自己的进度动。
 *     这条用 CSS 描边近似（拉不到 libass 那层），只是预览，最终以导出为准。
 */

import type {
  AnimationCatalog, AnimationPreset, SubtitleStyleSpec, TextAnimationSpec,
} from '../../api/types'
import { cssFontPerInk } from '../../lib/subtitleStyle'
import {
  animationOf, assColorToCss, charsAt, framesOf, headAt, particlesAt,
  stateAt, sweepCharsAt, type AnimationState,
} from '../../lib/textAnimation'
import { SubtitlePreviewText } from './SubtitlePreviewText'

export interface AnimatedSubtitlePreviewProps {
  animation: TextAnimationSpec
  catalog: AnimationCatalog | null
  style: SubtitleStyleSpec
  text: string
  fps: number
  /** 这一行总帧数（动画时长要夹进它里面） */
  lineFrames: number
  /** 相对这一行起点的帧号；>= lineFrames 表示已经落定 */
  localFrame: number
  frameHeightPx: number
  className?: string
  /** 样例预览用：压在画面正中，不按真实出字位置 */
  centered?: boolean
  /** 位移幅度缩放：面板方块只有 60px 高，按真实幅度会滑出方块，样例里缩一点才看得见。 */
  motionScale?: number
  /** 粒子最多画几颗（面板方块里不用画满，省 DOM/渲染开销）。 */
  particleLimit?: number
}

function clipPathOf(state: AnimationState,
                    direction: AnimationPreset['clip_direction']): string | undefined {
  if (state.clip === null) return undefined
  const hidden = (1 - state.clip) * 100
  if (direction === 'rtl') return `inset(0 0 0 ${hidden}%)`
  if (direction === 'btt') return `inset(${hidden}% 0 0 0)`
  if (direction === 'ttb') return `inset(0 0 ${hidden}% 0)`
  return `inset(0 ${hidden}% 0 0)`
}

function progressOf(frames: number, localFrame: number): number {
  if (frames <= 0) return 1
  return Math.min(Math.max(localFrame / frames, 0), 1)
}

export function AnimatedSubtitlePreview(props: AnimatedSubtitlePreviewProps) {
  const {
    animation, catalog, style, text, fps, lineFrames, localFrame, frameHeightPx,
    className, centered, motionScale = 1, particleLimit = 0,
  } = props
  const { preset } = animationOf(animation, catalog)
  if (!preset) {
    return (
      <SubtitlePreviewText
        className={className}
        style={style}
        frameHeightPx={frameHeightPx}
        text={text}
      />
    )
  }
  const frames = framesOf(animation, preset, catalog!.policy, fps, lineFrames)
  if (frames <= 0) {
    return (
      <SubtitlePreviewText
        className={className}
        style={style}
        frameHeightPx={frameHeightPx}
        text={text}
      />
    )
  }
  const inkPx = (style.size_pct / 100) * frameHeightPx
  const sampleStyle = centered ? { ...style, position_x: 0.5, position_y: 0.5 } : style
  const particleNodes = particlesAt(preset, text, frames, localFrame,
                                    sampleStyle, frameHeightPx, particleLimit).map((item, index) => {
    if (item.shape === 'star') {
      return (
        <span key={`p${index}`} style={{
          position: 'absolute',
          left: `${item.left}%`, top: `${item.top}%`,
          transform: 'translate(-50%, -50%)',
          color: item.color,
          fontSize: item.size * 1.8,
          lineHeight: 1,
          opacity: item.opacity,
          filter: item.blur > 0 ? `blur(${item.blur}px)` : undefined,
        }}>✦</span>
      )
    }
    return (
      <span key={`p${index}`} style={{
        position: 'absolute',
        left: `${item.left}%`, top: `${item.top}%`,
        width: item.size, height: item.size,
        marginLeft: -item.size / 2, marginTop: -item.size / 2,
        background: item.color,
        opacity: item.opacity,
        filter: item.blur > 0 ? `blur(${item.blur}px)` : undefined,
        transform: 'rotate(45deg)',
        borderRadius: 1,
      }} />
    )
  })
  const glow = preset.glow
  const glowFilter = glow
    ? `drop-shadow(0 0 ${Math.max(1, glow.blur * 0.35).toFixed(1)}px ${assColorToCss(glow.color)})`
    : undefined
  const headNodes = headAt(preset, text, frames, localFrame, sampleStyle, frameHeightPx)
    .map((item, index) => (
      <span key={`h${index}`} style={{
        position: 'absolute',
        left: `${(item.left / (frameHeightPx * 0.5625)) * 100}%`,
        top: `${(item.top / frameHeightPx) * 100}%`,
        width: item.radius * 2,
        height: item.radius * 2,
        marginLeft: -item.radius,
        marginTop: -item.radius,
        borderRadius: '50%',
        background: item.color,
        opacity: item.opacity,
        filter: `blur(${Math.min(item.blur * 0.5, 14).toFixed(1)}px)`,
      }} />
    ))
  const chars = charsAt(preset, text, frames, localFrame)
    ?? sweepCharsAt(preset, text, frames, localFrame)
  if (chars) {
    return (
      <div
        className={className}
        style={{
          position: 'absolute', inset: 0, pointerEvents: 'none',
          fontFamily: style.font, fontWeight: style.bold ? 800 : 400,
          fontSize: `${(inkPx * cssFontPerInk(style.font)).toFixed(2)}px`,
          lineHeight: 1.4, whiteSpace: 'nowrap',
          filter: glowFilter,
        }}
        aria-hidden="true"
      >
        {headNodes}
        <div style={{
          position: 'absolute',
          left: centered ? '50%' : `${style.position_x * 100}%`,
          top: centered ? '50%' : `${style.position_y * 100}%`,
          transform: `translate(-50%, -50%) scaleX(${style.width_scale})`,
          transformOrigin: 'center',
          display: 'flex',
          color: style.color,
          WebkitTextStroke: `${((style.outline_pct / 100) * frameHeightPx * 2).toFixed(2)}px `
            + style.outline_color,
          paintOrder: 'stroke',
        }}>
          {chars.map((item, index) => (
            <span key={`${item.char}-${index}`} style={{
              display: 'inline-block',
              opacity: item.visible ? item.opacity : 0,
              filter: item.blur && item.blur > 0.05
                ? `blur(${(item.blur * frameHeightPx / 1280 * 1.5).toFixed(1)}px)` : undefined,
              textShadow: preset?.glow
                ? `0 0 ${(preset.glow.blur * frameHeightPx / 1280 * 1.2).toFixed(1)}px `
                  + assColorToCss(preset.glow.color)
                : undefined,
              transform: `translate(${(item.moveX * inkPx * motionScale).toFixed(1)}px, `
                + `${(item.moveY * inkPx * motionScale).toFixed(1)}px) `
                + `rotate(${item.rotate.toFixed(1)}deg) scale(${item.scale.toFixed(3)})`,
            }}>{item.char}</span>
          ))}
        </div>
        {particleNodes}
      </div>
    )
  }

  const state = stateAt(preset, progressOf(frames, localFrame))
  // centered 只改"画在哪"，不该把动作也归零：否则方块里的滑动/跃进看起来是静止的。
  const moveX = state.moveX * inkPx * motionScale
  const moveY = state.moveY * inkPx * motionScale
  return (
    <div
      className={className}
      style={{
        position: 'absolute', inset: 0, pointerEvents: 'none',
        opacity: state.opacity,
        transform: `translate(${moveX.toFixed(1)}px, ${moveY.toFixed(1)}px) `
          + `rotate(${state.rotate.toFixed(1)}deg) scale(${state.scale.toFixed(3)})`,
        transformOrigin: 'center',
        filter: glowFilter,
      }}
    >
      {headNodes}
      <div style={{
        position: 'absolute', inset: 0,
        clipPath: clipPathOf(state, preset.clip_direction),
      }}>
        <SubtitlePreviewText
          style={centered ? { ...style, position_x: 0.5, position_y: 0.5 } : style}
          frameHeightPx={frameHeightPx}
          text={text}
        />
      </div>
      {particleNodes}
    </div>
  )
}

/** 给调用方算"动画到底几帧"用（样例循环、成片预览的时长都以它为准）。 */
export function animationFramesOf(animation: TextAnimationSpec,
                                  catalog: AnimationCatalog | null,
                                  fps: number, lineFrames: number): number {
  const { preset } = animationOf(animation, catalog)
  if (!preset || !catalog) return 0
  return framesOf(animation, preset, catalog.policy, fps, lineFrames)
}
