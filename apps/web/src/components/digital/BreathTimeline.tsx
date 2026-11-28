/** 气口对比：真实波形 + 红色被剪停顿；不列“剪切1/2/3”。 */

import type { BreathCutView } from '../../api/clientDigitalHumanBreath'
import { formatDuration } from '../../lib/format'

interface BreathTimelineProps {
  originalSec: number
  processedSec: number
  waveform: number[]
  processedWaveform: number[]
  cuts: BreathCutView[]
}

export function BreathTimeline({
  originalSec, processedSec, waveform, processedWaveform, cuts,
}: BreathTimelineProps) {
  const total = Math.max(originalSec, 0.001)
  return (
    <div className="dh-breath-timeline">
      <WaveRow label="原始" waveform={waveform} cuts={cuts} total={total} />
      <WaveRow label="处理后" waveform={processedWaveform} cuts={[]} total={total} />
      <div className="dh-breath-legend">
        <span><i className="green" />保留的声音</span>
        <span><i className="red" />被剪掉的停顿</span>
        <span className="right">
          {formatDuration(originalSec)} <b>→</b> {formatDuration(processedSec)}
        </span>
      </div>
      <div className="dh-breath-axis">
        {axisMarks(total).map((mark) => <span key={mark}>{mark}s</span>)}
      </div>
    </div>
  )
}

function axisMarks(total: number): number[] {
  const step = total > 30 ? 10 : 5
  const marks: number[] = []
  for (let value = 0; value <= total + 0.001; value += step) {
    marks.push(Math.min(value, Math.round(total)))
  }
  if (marks[marks.length - 1] !== Math.round(total)) {
    marks.push(Math.round(total))
  }
  return marks
}

function WaveRow({ label, waveform, cuts, total }: {
  label: string
  waveform: number[]
  cuts: BreathCutView[]
  total: number
}) {
  return (
    <div className="dh-breath-wave-row">
      <span className="dh-breath-row-label">{label}</span>
      <div className="dh-breath-wave">
        {waveform.map((value, index) => (
          <i key={index} className="dh-breath-wave-bar"
             style={{ height: `${Math.max(4, value * 100)}%` }} />
        ))}
        {cuts.map((cut, index) => (
          <span key={index} className="dh-breath-cut-band"
                style={{
                  left: `${cut.start_sec / total * 100}%`,
                  width: `${Math.max(0.4, (cut.end_sec - cut.start_sec) / total * 100)}%`,
                }}
                title={`${cut.start_sec.toFixed(2)}s–${cut.end_sec.toFixed(2)}s`} />
        ))}
      </div>
    </div>
  )
}
