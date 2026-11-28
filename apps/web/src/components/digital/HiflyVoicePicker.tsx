/** 飞影自带克隆音直出：选一个音色，不生成中间音频。 */

import { useState } from 'react'
import type { HiflyVoice } from '../../api/clientDigitalHuman'
import { Icon } from '../ui/Icon'

function manualVoice(id: string): HiflyVoice {
  return { voice: id, title: '手填飞影声音', type: null, rate: '', volume: '', pitch: '' }
}

function ManualVoiceRow({ onPick }: { onPick: (voice: HiflyVoice) => void }) {
  const [value, setValue] = useState('')
  const id = value.trim()
  return (
    <div className="dh-manual-voice">
      <Icon name="volume" size={16} />
      <input className="input" value={value} placeholder="粘贴飞影网页声音 ID"
             onChange={(event) => setValue(event.target.value)} />
      <button type="button" className="btn btn-sm" disabled={!id}
              onClick={() => onPick(manualVoice(id))}>
        使用这个声音
      </button>
    </div>
  )
}

function HiflyVoiceRow({ voices, loading, voice, onPick, error }: {
  voices: HiflyVoice[]
  loading: boolean
  voice: HiflyVoice | null
  onPick: (voice: HiflyVoice) => void
  error: string
}) {
  if (loading) {
    return <div className="dh-voice-empty"><Icon name="volume" size={16} />正在读取飞影音色…</div>
  }
  if (error) {
    return <div className="dh-inline-error"><Icon name="warning" size={15} /><span>{error}</span></div>
  }
  if (voices.length === 0) {
    return (
      <div className="dh-hifly-manual">
        <div className="dh-voice-empty">
          <Icon name="volume" size={16} />
          API 没有返回这个账号的克隆音；可以从网页声音详情复制 ID 直接使用。
        </div>
        {voice && (
          <div className="dh-voice-pick">
            <span className="dh-voice-badge"><Icon name="check" size={15} /></span>
            <span className="dh-voice-copy">
              <strong>{voice.title || '手填飞影声音'}</strong>
              <small>{voice.voice}</small>
            </span>
          </div>
        )}
        <ManualVoiceRow onPick={onPick} />
      </div>
    )
  }
  return (
    <label className="dh-voice-pick">
      <span className="dh-voice-badge"><Icon name="volume" size={15} /></span>
      <span className="dh-voice-copy">
        <strong>飞影克隆音</strong>
        <small>用自己的声音直接合成整条数字人</small>
      </span>
      <select className="input" value={voice?.voice ?? ''}
              onChange={(event) => {
                const picked = voices.find((item) => item.voice === event.target.value)
                if (picked) onPick(picked)
              }}>
        <option value="">选择飞影音色</option>
        {voices.map((item) => (
          <option key={item.voice} value={item.voice}>{item.title || '未命名音色'}</option>
        ))}
      </select>
    </label>
  )
}

export function HiflyVoicePath({ voices, loading, voice, onPick, busy, reason, error, onGenerate }: {
  voices: HiflyVoice[]
  loading: boolean
  voice: HiflyVoice | null
  onPick: (voice: HiflyVoice) => void
  busy: string | null
  reason: string
  error: string
  onGenerate: () => void
}) {
  return (
    <div className="dh-hifly">
      <HiflyVoiceRow voices={voices} loading={loading} voice={voice}
                     onPick={onPick} error={error} />
      <div className="dh-hifly-foot">
        <button type="button" className="btn btn-primary btn-lg"
                disabled={busy !== null || Boolean(reason)} title={reason || ''}
                onClick={onGenerate}>
          <Icon name="sparkles" size={17} />
          {busy === 'generate' ? '提交中…' : '生成数字人'}
        </button>
        <span className={reason ? 'dh-hifly-reason warn' : 'dh-hifly-reason'}>
          {reason || '飞影音色直出：不生成中间音频，直接合成整条。'}
        </span>
      </div>
    </div>
  )
}
