/** 创作页复用的两行控件：Fish 音色行 + 语速/音量。 */

import type { FishVoice } from '../../api/clientDigitalHuman'
import { Icon } from '../ui/Icon'

export function FishVoiceRow({ voice, onOpen }: { voice: FishVoice | null; onOpen: () => void }) {
  if (!voice) {
    return (
      <div className="dh-fish-choose">
        <Icon name="volume" size={16} />
        <span className="dh-fish-choose-copy">还没选 Fish 音色：先用自己克隆的声音。</span>
        <button type="button" className="btn btn-sm" onClick={onOpen}>选择音色</button>
      </div>
    )
  }
  return (
    <div className="dh-fish-voice">
      <span className="dh-fish-badge"><Icon name="volume" size={15} /></span>
      <span className="dh-fish-copy">
        <strong title={voice.title}>{voice.title || '未命名音色'}</strong>
        <small>Fish 克隆音 · {voice.languages.join(' / ') || '语言未知'} · {voice.samples.length} 条样本</small>
      </span>
      <button type="button" className="btn btn-sm btn-ghost" onClick={onOpen}>更换</button>
    </div>
  )
}

export function TuningRow({ speed, volume, onSpeed, onVolume }: {
  speed: number
  volume: number
  onSpeed: (value: number) => void
  onVolume: (value: number) => void
}) {
  return (
    <div className="dh-tune">
      <span className="dh-tune-item">
        语速
        <input type="range" min={0.5} max={2} step={0.1} value={speed}
               aria-label="语速" onChange={(event) => onSpeed(Number(event.target.value))} />
        <b>{speed.toFixed(1)}x</b>
      </span>
      <span className="dh-tune-item">
        音量
        <input type="range" min={-20} max={20} step={1} value={volume}
               aria-label="音量" onChange={(event) => onVolume(Number(event.target.value))} />
        <b>{volume} dB</b>
      </span>
    </div>
  )
}
