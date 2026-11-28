/** 数字人创作页：写文案 → Fish 音频试听确认 / 飞影音色直出 → 提交飞影。 */

import { useEffect, useState } from 'react'
import {
  approveDigitalHumanAudio,
  createDigitalHumanTask,
  generateDigitalHumanAudio,
  generateDigitalHumanVideo,
  getDigitalHumanTask,
  listHiflyVoices,
  updateDigitalHumanScript,
  type DigitalHumanTask,
  type FishVoice,
  type HiflyVoice,
} from '../api/clientDigitalHuman'
import { AppShell } from '../components/AppShell'
import { AudioDriveCard } from '../components/digital/AudioDriveCard'
import {
  AvatarSide, DriverTabs, GenerateRow, ScriptBox, SubmittedNote, VoiceSourcePick,
  CHARS_PER_SEC, CREATE_COL, CREATE_GRID, MAX_CHARS, MAX_SEC, MIN_CHARS,
  type DriverKind,
} from '../components/digital/CreatePagePanels'
import { FishAudioDraft, type AudioBusy } from '../components/digital/FishAudioDraft'
import { FishVoiceDialog } from '../components/digital/FishVoiceDialog'
import { FishVoiceRow, TuningRow } from '../components/digital/FishVoiceRow'
import { HiflyVoicePath } from '../components/digital/HiflyVoicePicker'
import { EmptyState } from '../components/ui/EmptyState'
import { Icon } from '../components/ui/Icon'
import { useLibrary } from '../hooks/useLibrary'
import { describeError } from '../lib/errors'
import { toast } from '../lib/toast'
import '../styles/digitalHuman.css'

/** 形象参数走 hash query：首页点形象时带上 avatar/title/封面。 */
function readLaunchParams(): { avatar: string; title: string; taskId: string; cover: string } {
  const raw = window.location.hash.replace(/^#/, '')
  const query = raw.split('?')[1] ?? ''
  const params = new URLSearchParams(query)
  return {
    avatar: params.get('avatar') ?? '',
    title: params.get('title') ?? '',
    taskId: params.get('task') ?? '',
    cover: params.get('cover') ?? '',
  }
}

/** 后端 title 最长 20 字，取文案开头当任务名。 */
function taskTitleOf(text: string, avatarTitle: string): string {
  const head = text.replace(/\s+/g, '').slice(0, 12)
  return (head || avatarTitle || '数字人任务').slice(0, 20)
}

export function DigitalHumanCreatePage() {
  const { overview } = useLibrary()
  const [params] = useState(readLaunchParams)
  const [text, setText] = useState('')
  const [voiceSource, setVoiceSource] = useState<'fish' | 'hifly'>('fish')
  const [voice, setVoice] = useState<FishVoice | null>(null)
  const [hiflyVoice, setHiflyVoice] = useState<HiflyVoice | null>(null)
  const [hiflyVoices, setHiflyVoices] = useState<HiflyVoice[]>([])
  const [hiflyLoading, setHiflyLoading] = useState(false)
  const [hiflyError, setHiflyError] = useState('')
  const [dialogOpen, setDialogOpen] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [volume, setVolume] = useState(0)
  const [task, setTask] = useState<DigitalHumanTask | null>(null)
  const [audioTask, setAudioTask] = useState<DigitalHumanTask | null>(null)
  const [driver, setDriver] = useState<DriverKind>('text')
  const [busy, setBusy] = useState<AudioBusy>(null)
  const [error, setError] = useState('')

  const chars = text.trim().length
  const estSec = Math.round(chars / CHARS_PER_SEC)
  const overLimit = chars > MAX_CHARS || estSec > MAX_SEC
  const activeTask = driver === 'audio' ? audioTask : task
  const submitted = activeTask !== null
    && (activeTask.status === 'generating' || activeTask.status === 'queued'
      || activeTask.status === 'ready')
  const audioReady = task !== null && task.audio_status !== 'none' && !submitted
  const stale = task !== null && !submitted
    && (task.text !== text.trim() || task.fish_voice_id !== (voice?.id ?? '')
      || (task.audio_status === 'ready'
        && (task.audio_params?.speed !== speed || task.audio_params?.volume !== volume)))

  function fail(exc: unknown) {
    const message = describeError(exc)
    setError(message)
    toast('error', message)
  }

  useEffect(() => {
    const refresh = () => {
      if (voiceSource === 'hifly') void loadHiflyVoices()
    }
    window.addEventListener('cut:settings-changed', refresh)
    return () => window.removeEventListener('cut:settings-changed', refresh)
  }, [voiceSource])

  async function loadHiflyVoices() {
    if (hiflyLoading) return
    setHiflyLoading(true)
    setHiflyError('')
    try {
      setHiflyVoices(await listHiflyVoices())
    } catch (exc) {
      setHiflyError(describeError(exc))
    } finally {
      setHiflyLoading(false)
    }
  }

  function changeSource(next: 'fish' | 'hifly') {
    setVoiceSource(next)
    if (next === 'hifly' && hiflyVoices.length === 0) void loadHiflyVoices()
  }

  useEffect(() => {
    if (!params.taskId) return
    let alive = true
    getDigitalHumanTask(params.taskId)
      .then((loaded) => {
        if (!alive) return
        setText(loaded.text)
        setVoiceSource(loaded.voice_source)
        if (loaded.mode === 'audio') {
          setAudioTask(loaded)
          setDriver('audio')
          return
        }
        setTask(loaded)
        if (loaded.voice_source === 'hifly') {
          setHiflyVoice(loaded.hifly_voice_id ? {
            voice: loaded.hifly_voice_id,
            title: loaded.hifly_voice_title || '飞影音色',
            type: null, rate: '', volume: '', pitch: '',
          } : null)
          void loadHiflyVoices()
        } else if (loaded.fish_voice_id) {
          setVoice({
            id: loaded.fish_voice_id,
            title: loaded.fish_voice_title || 'Fish 音色',
            state: 'trained', languages: [], samples: [], created_at: '',
          })
        }
      })
      .catch((exc) => { if (alive) fail(exc) })
    return () => { alive = false }
  }, [params.taskId])

  /** 草稿任务改文案/音色后先更新同一条任务，避免“重新生成还用旧文案”。 */
  async function ensureTask(): Promise<DigitalHumanTask> {
    const body = { text: text.trim(), voiceId: voice?.id ?? '' }
    if (task && (task.status === 'draft' || task.status === 'failed')) {
      if (task.text === body.text && task.fish_voice_id === body.voiceId) return task
      const updated = await updateDigitalHumanScript(task.id, {
        text: body.text,
        fish_voice_id: body.voiceId,
        fish_voice_title: voice?.title ?? '',
      })
      setTask(updated)
      return updated
    }
    if (task && task.text === body.text && task.fish_voice_id === body.voiceId) return task
    if (task) toast('info', '这条已经生成过成片，会新开一个任务')
    const created = await createDigitalHumanTask({
      title: taskTitleOf(body.text, params.title),
      mode: 'text',
      avatar_id: params.avatar,
      avatar_title: params.title,
      voice_source: 'fish',
      fish_voice_id: body.voiceId,
      fish_voice_title: voice?.title ?? '',
      text: body.text,
    })
    setTask(created)
    return created
  }

  async function generateAudio() {
    if (!voice || busy !== null) return
    setBusy('audio')
    setError('')
    try {
      const current = await ensureTask()
      setTask(await generateDigitalHumanAudio(current.id, { speed, volume }))
      toast('ok', '音频生成好了，先试听一遍')
    } catch (exc) {
      fail(exc)
    } finally {
      setBusy(null)
    }
  }

  async function submitToHifly() {
    if (!task || busy !== null) return
    if (stale) {
      toast('error', '文案或音色改过了，先点「重新生成」')
      return
    }
    setBusy('approve')
    setError('')
    try {
      let current = task
      if (current.audio_status !== 'approved') {
        current = await approveDigitalHumanAudio(current.id)
        setTask(current)
      }
      setBusy('generate')
      setTask(await generateDigitalHumanVideo(current.id))
      toast('ok', '已提交飞影，回首页看进度')
    } catch (exc) {
      fail(exc)
    } finally {
      setBusy(null)
    }
  }

  async function generateHifly() {
    if (!hiflyVoice || busy !== null) return
    setBusy('generate')
    setError('')
    try {
      const same = task !== null && task.voice_source === 'hifly'
        && task.text === text.trim() && task.hifly_voice_id === hiflyVoice.voice
      const current = same ? task : await createDigitalHumanTask({
        title: taskTitleOf(text.trim(), params.title),
        mode: 'text',
        avatar_id: params.avatar,
        avatar_title: params.title,
        voice_source: 'hifly',
        hifly_voice_id: hiflyVoice.voice,
        hifly_voice_title: hiflyVoice.title,
        text: text.trim(),
      })
      setTask(await generateDigitalHumanVideo(current.id))
      toast('ok', '已提交飞影，回首页看进度')
    } catch (exc) {
      fail(exc)
    } finally {
      setBusy(null)
    }
  }

  if (!params.avatar) {
    return (
      <AppShell active="digitalHuman" overview={overview} wide>
        <EmptyState icon="user" title="没带形象参数"
          hint="从数字人成片首页点一个形象进来，才知道用哪个人。">
          <a className="btn btn-sm" href="#/digital-human">回首页选形象</a>
        </EmptyState>
      </AppShell>
    )
  }

  const reason = !voice ? '先选一条 Fish 音色'
    : chars < MIN_CHARS ? `至少写 ${MIN_CHARS} 个字`
      : overLimit ? `超过 2 分钟（约 ${MAX_CHARS} 字），删减后再试`
        : ''
  const hiflyReason = !hiflyVoice ? '先选一条飞影音色'
    : chars < MIN_CHARS ? `至少写 ${MIN_CHARS} 个字`
      : overLimit ? `超过 2 分钟（约 ${MAX_CHARS} 字），删减后再试`
        : ''

  return (
    <>
      <AppShell active="digitalHuman" overview={overview} wide>
        <a className="back" href="#/digital-human">
          <Icon name="chevron-left" size={14} />返回数字人成片
        </a>
        <header className="dh-head">
          <div>
            <span className="eyebrow">数字人成片</span>
            <h1 className="dh-title">新建数字人任务</h1>
            <p className="dh-sub">提交后回到数字人成片，在右侧任务列表查看进度。</p>
          </div>
        </header>
        {error && (
          <div className="dh-inline-error" style={{ marginBottom: 16 }}>
            <Icon name="warning" size={15} /><span>{error}</span>
          </div>
        )}
        <section className="dh-panel">
          <header className="dh-panel-head">
            <span className="dh-step">1</span>
            <h2>生成数字人原片</h2>
            <span className="chip">{driver === 'audio' ? '音频驱动' : '文本驱动'}</span>
          </header>
          <div style={CREATE_GRID}>
            <AvatarSide title={params.title} coverUrl={params.cover} />
            <div style={CREATE_COL}>
              <DriverTabs value={driver} onChange={setDriver} />
              {submitted && activeTask ? (
                <SubmittedNote task={activeTask} onAgain={() => {
                  if (driver === 'audio') setAudioTask(null)
                  else setTask(null)
                  setError('')
                }} />
              ) : driver === 'audio' ? (
                <AudioDriveCard task={audioTask} avatarId={params.avatar}
                  avatarTitle={params.title} onTaskChange={setAudioTask} />
              ) : (
                <>
                  <VoiceSourcePick value={voiceSource} onChange={changeSource} />
                  <ScriptBox text={text} chars={chars} estSec={estSec} overLimit={overLimit}
                    disabled={busy !== null} onChange={setText} />
                  {voiceSource === 'fish' ? (
                    <>
                      <FishVoiceRow voice={voice} onOpen={() => setDialogOpen(true)} />
                      <TuningRow speed={speed} volume={volume}
                        onSpeed={setSpeed} onVolume={setVolume} />
                      {audioReady && task ? (
                        <FishAudioDraft task={task} busy={busy} blocked={stale}
                          onRegenerate={() => void generateAudio()}
                          onTaskChange={setTask}
                          onSubmit={() => void submitToHifly()} />
                      ) : (
                        <GenerateRow reason={reason} busy={busy}
                          onGenerate={() => void generateAudio()} />
                      )}
                    </>
                  ) : (
                    <HiflyVoicePath voices={hiflyVoices} loading={hiflyLoading}
                      voice={hiflyVoice} onPick={setHiflyVoice} busy={busy}
                      reason={hiflyReason} error={hiflyError}
                      onGenerate={() => void generateHifly()} />
                  )}
                </>
              )}
            </div>
          </div>
        </section>
      </AppShell>
      {dialogOpen && (
        <FishVoiceDialog currentId={voice?.id ?? ''} onClose={() => setDialogOpen(false)}
          onPick={(picked) => { setVoice(picked); setDialogOpen(false) }} />
      )}
    </>
  )
}
