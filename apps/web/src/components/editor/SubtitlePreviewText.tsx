/** 字幕预览：单层 SVG 画「外描边 + 填充」；支持多行、逐段颜色/描边和行距。 */

import type { SubtitleHighlight, SubtitleStyleSpec } from '../../api/types'
import { subtitleFrameCss, subtitleTextPaint } from '../../lib/subtitleStyle'

export interface SubtitlePreviewTextProps {
  style: SubtitleStyleSpec
  frameHeightPx: number
  text: string
  highlights?: SubtitleHighlight[]
  className?: string
}

interface Run { text: string; fill: string; outline: string }

function colorOf(value: string | undefined, fallback: string): string {
  return value && /^#[0-9a-f]{6}$/i.test(value) ? value : fallback
}

function runColor(highlights: SubtitleHighlight[], index: number, style: SubtitleStyleSpec) {
  let hit: SubtitleHighlight | undefined
  for (const item of highlights) if (item.start <= index && index < item.end) hit = item
  return {
    fill: colorOf(hit?.color, style.color),
    outline: colorOf(hit?.outline_color, style.outline_color),
  }
}

function runsOf(text: string, highlights: SubtitleHighlight[], offset: number,
                style: SubtitleStyleSpec): Run[] {
  const runs: Run[] = []
  for (let index = 0; index < text.length; index += 1) {
    const color = runColor(highlights, offset + index, style)
    const last = runs[runs.length - 1]
    if (last && last.fill === color.fill && last.outline === color.outline) last.text += text[index]
    else runs.push({ text: text[index], ...color })
  }
  return runs
}

export function SubtitlePreviewText(props: SubtitlePreviewTextProps) {
  const { style, frameHeightPx, text, highlights = [], className } = props
  const paint = subtitleTextPaint(style, frameHeightPx)
  const inkPx = (style.size_pct / 100) * frameHeightPx
  const lineAdvance = inkPx * 1.35 + (style.line_spacing_pct / 100) * frameHeightPx
  const lines = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n')
  const middle = (lines.length - 1) / 2
  let offset = 0
  return (
    <div className={className ? `ed-subt-frame ${className}` : 'ed-subt-frame'}
      style={subtitleFrameCss(style, frameHeightPx)}>
      <div aria-hidden="true" className="ed-subt-measure" style={{ visibility: 'hidden' }}>
        {lines.map((line, index) => (
          <div key={index} style={{ whiteSpace: 'pre', lineHeight: 1.15 }}>{line || '\u00a0'}</div>
        ))}
      </div>
      <svg style={{ position: 'absolute', inset: 0, width: '100%', height: '100%',
        overflow: 'visible', display: 'block' }} aria-hidden="true">
        <text x="50%" y="50%" textAnchor="middle" dominantBaseline="central"
          style={{ fill: paint.fillColor, stroke: paint.strokeColor,
            strokeWidth: `${paint.strokeWidthPx}px`, strokeLinejoin: 'round',
            strokeLinecap: 'round', paintOrder: 'stroke', filter: paint.shadowFilter }}>
          {lines.map((line, index) => {
            const runs = runsOf(line, highlights, offset, style)
            offset += line.length + 1
            return (
              <tspan key={index} x="50%" dy={index === 0 ? (0 - middle) * lineAdvance : lineAdvance}>
                {runs.map((run, runIndex) => (
                  <tspan key={runIndex} fill={run.fill} stroke={run.outline}
                    strokeWidth={`${paint.strokeWidthPx}px`} paintOrder="stroke">
                    {run.text}
                  </tspan>
                ))}
              </tspan>
            )
          })}
        </text>
      </svg>
    </div>
  )
}
