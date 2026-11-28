/** 选择 Fish 音色：只列本账号的音色，手动刷新、不轮询；试听走 /sample，样本地址在 samples 里。 */

import { useEffect, useRef, useState, type CSSProperties } from 'react'
import {
  fishVoiceSampleUrl,
  forgetFishVoice,
  listFishVoices,
  type FishVoice,
  type FishVoiceList,
} from '../../api/clientDigitalHuman'
import { describeError } from '../../lib/errors'
import { pad2 } from '../../lib/format'
import { toast } from '../../lib/toast'
import { EmptyState } from '../ui/EmptyState'
import { Icon } from '../ui/Icon'
import { Modal } from '../ui/Modal'
import { Spinner } from '../ui/Spinner'

export interface FishVoiceDialogProps {
  /** 当前已选音色 id；没有就传空串。 */
  currentId: string
  onPick: (voice: FishVoice) => void
  onClose: () => void
}

const S: Record<string, CSSProperties> = {
  sync: { display: 'flex', alignItems: 'center', gap: 8, fontSize: 11.5, color: 'var(--ink-3)' },
  syncOk: { color: 'var(--green)' },
  syncHint: { marginLeft: 'auto', color: 'var(--ink-4)' },
  list: {
    display: 'flex', flexDirection: 'column', gap: 8,
    maxHeight: 420, overflowY: 'auto', paddingRight: 4,
  },
  row: {
    display: 'flex', alignItems: 'center', gap: 10, padding: '10px 12px',
    border: '1px solid var(--line)', borderRadius: 'var(--r-sm)',
    background: 'var(--surface)',
  },
  rowOn: {
    display: 'flex', alignItems: 'center', gap: 10, padding: '10px 12px',
    border: '1px solid var(--brand-line)', borderRadius: 'var(--r-sm)',
    background: 'var(--brand-soft)',
  },
  rowOff: {
    display: 'flex', alignItems: 'center', gap: 10, padding: '10px 12px',
    border: '1px solid var(--line)', borderRadius: 'var(--r-sm)',
    background: 'var(--surface)', opacity: 0.55,
  },
  pick: {
    display: 'flex', alignItems: 'center', gap: 10, minWidth: 0, flex: 1,
    cursor: 'pointer',
  },
  thumb: {
    width: 34, height: 34, borderRadius: 9, flex: 'none',
    display: 'grid', placeItems: 'center',
    background: 'var(--surface-3)', color: 'var(--ink-3)',
  },
  copy: { minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 },
  name: { fontSize: 12.5, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' },
  meta: { fontSize: 10.5, color: 'var(--ink-3)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' },
  hidden: { display: 'none' },
}

function stateLabel(state: string): string {
  if (state === 'trained') return '已训练'
  if (state === 'training') return '训练中'
  return state || '状态未知'
}

function syncedText(syncedAt: string): string {
  const date = new Date(syncedAt)
  if (Number.isNaN(date.getTime())) return '还没同步过'
  return `上次同步 ${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

function metaOf(voice: FishVoice): string {
  const languages = voice.languages.length > 0 ? voice.languages.join(' / ') : '语言未知'
  const samples = voice.samples.length > 0 ? `${voice.samples.length} 条样本` : '没有样本'
  return `${languages} · ${stateLabel(voice.state)} · ${samples}`
}

function VoiceRows({ voices, selected, playing, onSelect, onAudition, onRemove }: {
  voices: FishVoice[]
  selected: string
  playing: string
  onSelect: (voice: FishVoice) => void
  onAudition: (voice: FishVoice) => void
  onRemove: (voice: FishVoice) => void
}) {
  return (
    <div style={S.list}>
      {voices.map((voice) => {
        const training = voice.state === 'training'
        const style = training ? S.rowOff : (selected === voice.id ? S.rowOn : S.row)
        return (
          <div key={voice.id} style={style}>
            <label style={S.pick}>
              <input type="radio" name="fish-voice" checked={selected === voice.id}
                     disabled={training} onChange={() => onSelect(voice)} />
              <span style={S.thumb}><Icon name="volume" size={16} /></span>
              <span style={S.copy}>
                <strong style={S.name} title={voice.title}>{voice.title || '未命名音色'}</strong>
                <small style={S.meta}>{metaOf(voice)}</small>
              </span>
            </label>
            <button type="button" className="btn btn-sm" disabled={training}
                    onClick={() => onAudition(voice)}>
              <Icon name={playing === voice.id ? 'pause' : 'play'} size={14} />
              {playing === voice.id ? '停止' : '试听'}
            </button>
            <button type="button" className="btn btn-sm btn-ghost" title="只从 Cut 列表移除，不删 Fish 声音"
                    onClick={() => onRemove(voice)}>
              移除
            </button>
          </div>
        )
      })}
    </div>
  )
}

export function FishVoiceDialog({ currentId, onPick, onClose }: FishVoiceDialogProps) {
  const [data, setData] = useState<FishVoiceList | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState(currentId)
  const [playing, setPlaying] = useState('')
  const [removing, setRemoving] = useState('')
  const audioRef = useRef<HTMLAudioElement>(null)

  // 打开时读一次本地缓存的音色；官网新增/删除后由用户点「刷新」。
  useEffect(() => {
    let alive = true
    listFishVoices(false)
      .then((list) => { if (alive) setData(list) })
      .catch((exc) => { if (alive) setError(describeError(exc)) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [])

  // 关弹窗就把样本停掉，否则声音会跟着跑回首页。
  useEffect(() => () => { audioRef.current?.pause() }, [])

  async function refresh() {
    setLoading(true)
    setError('')
    try {
      setData(await listFishVoices(true))
    } catch (exc) {
      setError(describeError(exc))
    } finally {
      setLoading(false)
    }
  }

  const voices = data?.voices ?? []
  const available = voices.filter((voice) => voice.state !== 'training')
  const picked = voices.find((voice) => voice.id === selected) ?? null

  function audition(voice: FishVoice) {
    const audio = audioRef.current
    if (!audio) return
    if (playing === voice.id) {
      audio.pause()
      setPlaying('')
      return
    }
    audio.src = fishVoiceSampleUrl(voice.id)
    setPlaying(voice.id)
    void audio.play().catch(() => {
      setPlaying('')
      toast('error', '这个音色的样本放不出来，换一个试试')
    })
  }

  function confirm() {
    if (!picked || picked.state === 'training') return
    audioRef.current?.pause()
    onPick(picked)
  }

  async function remove(voice: FishVoice) {
    if (!window.confirm(`只从 Cut 列表移除「${voice.title || '未命名音色'}」，不删除 Fish 声音，本地音频也保留。继续？`)) {
      return
    }
    setRemoving(voice.id)
    try {
      await forgetFishVoice(voice.id)
      setData((current) => current ? {
        ...current, voices: current.voices.filter((item) => item.id !== voice.id),
      } : current)
      if (selected === voice.id) setSelected('')
      toast('ok', '已从 Cut 列表移除；Fish 官网的声音还在')
    } catch (exc) {
      toast('error', describeError(exc))
    } finally {
      setRemoving('')
    }
  }

  return (
    <Modal open onClose={onClose} title="选择 Fish 音色"
      subtitle="只显示我自己账号里的声音" width={860}
      footer={(
        <>
          <span className="hint">试听只到样本为止，正式生成用创作页里的文案</span>
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button type="button" className="btn btn-primary"
                  disabled={!picked || picked.state === 'training'} onClick={confirm}>
            使用这个音色
          </button>
        </>
      )}>
      <div style={S.sync}>
        <span style={S.syncOk}><Icon name="check" size={14} /></span>
        <span>
          {data ? `${syncedText(data.synced_at)} · 共 ${voices.length} 个 · 可用 ${available.length} 个`
            : '正在读取音色…'}
        </span>
        <span style={S.syncHint}>官网新增/删除后点刷新</span>
        <button type="button" className="btn btn-sm" disabled={loading}
                onClick={() => void refresh()}>
          <Icon name="refresh" size={14} />{loading ? '同步中…' : '刷新'}
        </button>
      </div>
      {loading && !data ? (
        <div style={{ display: 'grid', placeItems: 'center', padding: '40px 0' }}>
          <Spinner label="正在读取 Fish 音色…" />
        </div>
      ) : null}
      {error && !data ? (
        <div className="dh-inline-error">
          <Icon name="warning" size={15} />
          <span>音色没读出来：{error}</span>
          <button type="button" className="btn btn-sm" onClick={() => void refresh()}>重试</button>
        </div>
      ) : null}
      {error && data ? (
        <div className="dh-inline-error">
          <Icon name="warning" size={15} />
          <span>刷新失败：{error}（下面是上次同步的列表）</span>
        </div>
      ) : null}
      {!loading && !error && voices.length === 0 ? (
        <EmptyState icon="volume" title="这个账号还没有 Fish 音色"
          hint="先去 Fish 官网克隆并训练一条声音，再回来点右上角刷新。" />
      ) : null}
      {voices.length > 0 ? (
        <VoiceRows voices={voices} selected={selected} playing={playing}
                   onSelect={(voice) => setSelected(voice.id)} onAudition={audition}
                   onRemove={(voice) => { if (!removing) void remove(voice) }} />
      ) : null}
      <audio ref={audioRef} onEnded={() => setPlaying('')} style={S.hidden} />
    </Modal>
  )
}
