/**
 * 字幕「字幕动画」面板：给**选中的那一条**字幕绑动画（不是全片）。
 *
 * 选法仿剪映：一个圆角方块一个动画，名字在下面，鼠标悬停自动播样例。
 * 时长滑杆按这条字幕的长度夹：最短 0（绑了但先不播），最长整行。
 */

import type { SubtitleLine, SubtitleStyleSpec, TextAnimationSpec } from '../../api/types'
import { ANIMATION_NONE, DEFAULT_ANIMATION_POLICY } from '../../api/typesAnimation'
import {
  describeAnimation, framesOf, normalizeAnimation, presetOf, secondsBounds,
} from '../../lib/textAnimation'
import { formatTimecode, framesToSec } from '../../lib/format'
import { SubtitleAnimationGrid } from './SubtitleAnimationGrid'
import { useAnimationCatalog } from './useAnimationCatalog'

export interface SubtitleAnimationPanelProps {
  /** 当前选中的字幕；没选就显示提示。 */
  line: SubtitleLine | null
  style: SubtitleStyleSpec
  fps: number
  busy: boolean
  /** 只改这一条。 */
  onChange: (lineId: string, patch: Partial<TextAnimationSpec>) => void
  onClear: (lineId: string) => void
  onSelectLine: (lineId: string | null) => void
}

export function SubtitleAnimationPanel(props: SubtitleAnimationPanelProps) {
  const { line, style, fps, busy, onChange, onClear, onSelectLine } = props
  const catalog = useAnimationCatalog()
  const policy = catalog?.policy ?? DEFAULT_ANIMATION_POLICY

  if (!line) {
    return (
      <div className="ed-anim-panel">
        <div className="ed-anim-empty">
          先点一条字幕（左边列表或下面时间轴上的字幕块），再给它选动画。
          <br />
          动画只绑在选中的那条上，其它字幕不受影响。
        </div>
        {catalog && catalog.presets.length > 0 ? (
          <SubtitleAnimationGrid
            catalog={catalog}
            policy={policy}
            style={style}
            fps={fps}
            value={ANIMATION_NONE}
            disabled
            onPick={() => onSelectLine(null)}
          />
        ) : null}
      </div>
    )
  }

  const animation = normalizeAnimation(line.animation)
  const preset = presetOf(catalog, animation.preset)
  const lineFrames = line.end_frame - line.start_frame
  const frames = preset ? framesOf(animation, preset, policy, fps, lineFrames) : 0
  const bounds = secondsBounds(lineFrames, fps)
  const seconds = frames / fps

  const pick = (presetId: string) => {
    if (presetId === ANIMATION_NONE) {
      onClear(line.id)
      return
    }
    // 换动画时：用户自己调过时长（>0）就保留；当前是 0 就先不带着走，
    // 否则换了新动画也还是"不播"，看起来像没生效。
    const keepFrames = animation.frames !== undefined && animation.frames > 0
    onChange(line.id, keepFrames ? { preset: presetId } : { preset: presetId, frames: undefined })
  }

  return (
    <div className="ed-anim-panel">
      <div className="ed-anim-current">
        <span className="ed-anim-label">当前字幕</span>
        <b title={line.text}>{line.text || '（空）'}</b>
        <span className="ed-anim-time">
          {formatTimecode(framesToSec(line.start_frame, fps))}
          {' · '}
          {(lineFrames / fps).toFixed(1)}s
        </span>
      </div>
      <SubtitleAnimationGrid
        catalog={catalog}
        policy={policy}
        style={style}
        fps={fps}
        value={preset ? preset.id : ANIMATION_NONE}
        disabled={busy || !catalog || catalog.presets.length === 0}
        onPick={pick}
      />
      {preset ? (
        <>
          <label className="ed-style-slider">
            <span className="ed-style-label">时长</span>
            <input
              type="range"
              min={bounds.min}
              max={bounds.max}
              step={1 / fps}
              value={Math.min(Math.max(seconds, bounds.min), bounds.max)}
              disabled={busy}
              onChange={(event) => onChange(line.id, {
                frames: Math.round(Number(event.target.value) * fps),
              })}
            />
            <span className="ed-style-value">{seconds.toFixed(1)}s</span>
          </label>
          <div className="ed-anim-tip">
            {describeAnimation(animation, catalog, fps)}
            {preset.effect
              ? ' · 这行动画由整行特效层出片，预览按帧显示'
              : ' · 样例为近似，最终以导出为准'}
            {!preset.effect && preset.per_char ? ' · 逐字动画按每个字错开' : ''}
            {!preset.effect && preset.char_reveal ? ' · 一个字一个字直接出现' : ''}
            {!preset.effect && preset.texture ? ' · 导出用剪映原版粒子贴图（预览是近似）' : ''}
          </div>
        </>
      ) : (
        <div className="ed-anim-tip">
          这条字幕目前没有动画。悬停方块看效果，点一下绑上去。
        </div>
      )}
      {!catalog || catalog.presets.length === 0 ? (
        <div className="ed-anim-tip">
          动画预设表没加载出来（后端 config/text_animations.json）。
        </div>
      ) : null}
    </div>
  )
}
