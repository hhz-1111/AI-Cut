/** 音频驱动：选/拖音频 → 上传（后端量真实时长，5–120 秒）→ 试听 → 确认生成数字人。 */

import { useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import {
  approveDigitalHumanAudio,
  createDigitalHumanTask,
  digitalHumanAudioUrl,
  generateDigitalHumanVideo,
  uploadDigitalHumanAudio,
  type DigitalHumanTask,
} from '../../api/clientDigitalHuman'
import { describeError } from '../../lib/errors'
import { formatDuration } from '../../lib/format'
import { toast } from '../../lib/toast'
import { Icon } from '../ui/Icon'

const ACCEPT = '.mp3,.m4a,.wav,audio/mpeg,audio/mp4,audio/x-m4a,audio/wav,audio/x-wav'
const SUFFIXES = ['.mp3', '.m4a', '.wav']
const MIN_SEC = 5
const MAX_SEC = 120
const MAX_BYTES = 100 * 1024 * 1024

function suffixOf(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot >= 0 ? name.slice(dot).toLowerCase() : ''
}

function fileNameOf(path: string): string {
  return path.replace(/\\/g, '/').split('/').pop() ?? ''
}

/** 后端落盘统一叫 audio.{ext}：重开页面时用任务名还原一个像文件名的显示。 */
function displayNameOf(task: DigitalHumanTask | null, remembered: string): string {
  if (remembered) return remembered
  if (!task) return '已上传音频'
  const base = fileNameOf(task.audio_path)
  if (task.title && (!base || base.startsWith('audio.'))) {
    return `${task.title}${suffixOf(base) || '.mp3'}`
  }
  return base || '已上传音频'
}

/** 上传前先读真实时长，超 2 分钟直接拦（后端还会再校验一次）。 */
function readDuration(file: File): Promise<number> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const audio = new Audio()
    const done = (value: number | null) => {
      URL.revokeObjectURL(url)
      audio.src = ''
      if (value === null) reject(new Error('音频读不出来，换一个文件试试'))
      else resolve(value)
    }
    audio.preload = 'metadata'
    audio.onloadedmetadata = () => done(Number.isFinite(audio.duration) ? audio.duration : null)
    audio.onerror = () => done(null)
    audio.src = url
  })
}

interface AudioDriveCardProps {
  task: DigitalHumanTask | null
  avatarId: string
  avatarTitle: string
  onTaskChange: (task: DigitalHumanTask) => void
}

export function AudioDriveCard({ task, avatarId, avatarTitle, onTaskChange }: AudioDriveCardProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState<'' | 'uploading' | 'confirming'>('')
  const [dragging, setDragging] = useState(false)
  const [fileName, setFileName] = useState('')

  const uploaded = task !== null && task.mode === 'audio'
    && task.audio_status !== 'none' && Boolean(task.audio_path)
  const name = displayNameOf(task, fileName)

  function fail(exc: unknown) {
    toast('error', describeError(exc))
  }

  async function ensureTask(file: File): Promise<DigitalHumanTask> {
    if (task && task.mode === 'audio' && (task.status === 'draft' || task.status === 'failed')) {
      return task
    }
    const title = file.name.replace(/\.[^.]+$/, '').trim().slice(0, 20)
    const created = await createDigitalHumanTask({
      title: title || avatarTitle || '数字人任务',
      mode: 'audio',
      avatar_id: avatarId,
      avatar_title: avatarTitle,
    })
    onTaskChange(created)
    return created
  }

  async function pick(file: File) {
    if (busy) return
    if (!SUFFIXES.includes(suffixOf(file.name))) {
      toast('error', '音频只支持 mp3 / m4a / wav')
      return
    }
    if (file.size > MAX_BYTES) {
      toast('error', '音频超过 100MB，换一个小一点的文件')
      return
    }
    setBusy('uploading')
    try {
      const duration = await readDuration(file)
      if (duration < MIN_SEC || duration > MAX_SEC) {
        toast('error', `音频 ${Math.round(duration)} 秒，必须在 ${MIN_SEC} 秒到 2 分钟之间`)
        return
      }
      const current = await ensureTask(file)
      const updated = await uploadDigitalHumanAudio(current.id, file)
      setFileName(file.name)
      onTaskChange(updated)
    } catch (exc) {
      fail(exc)
    } finally {
      setBusy('')
    }
  }

  async function confirm() {
    if (!task || busy) return
    setBusy('confirming')
    try {
      let current = task
      if (current.audio_status !== 'approved') {
        current = await approveDigitalHumanAudio(current.id)
        onTaskChange(current)
      }
      const generated = await generateDigitalHumanVideo(current.id)
      onTaskChange(generated)
      toast('ok', '已提交飞影，回首页看进度')
    } catch (exc) {
      fail(exc)
    } finally {
      setBusy('')
    }
  }

  function changeFile(event: ChangeEvent<HTMLInputElement>) {
    const picked = event.target.files?.[0]
    event.target.value = ''
    if (picked) void pick(picked)
  }

  function drop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragging(false)
    const picked = event.dataTransfer.files[0]
    if (picked) void pick(picked)
  }

  const fileInput = (
    <input ref={inputRef} type="file" accept={ACCEPT} hidden onChange={changeFile} />
  )

  if (!uploaded || !task) {
    const classes = ['dh-audio-drop', dragging ? 'on' : '', busy === 'uploading' ? 'busy' : '']
      .filter(Boolean).join(' ')
    return (
      <div className={classes} role="button" tabIndex={0} aria-disabled={busy !== ''}
           onClick={() => { if (!busy) inputRef.current?.click() }}
           onKeyDown={(event) => {
             if (event.key !== 'Enter' && event.key !== ' ') return
             event.preventDefault()
             if (!busy) inputRef.current?.click()
           }}
           onDragOver={(event) => {
             event.preventDefault()
             if (!busy) setDragging(true)
           }}
           onDragLeave={() => setDragging(false)}
           onDrop={drop}>
        {fileInput}
        <span className="dh-audio-drop-ic"><Icon name="upload" size={20} /></span>
        <div className="dh-audio-drop-main">
          <strong>{busy === 'uploading' ? '上传中…' : '把音频拖到这里，或者选择文件'}</strong>
          <small>MP3 / M4A / WAV · 2 分钟以内</small>
        </div>
        <span className="btn btn-sm">{busy === 'uploading' ? '上传中…' : '选择文件'}</span>
      </div>
    )
  }

  return (
    <section className="dh-audio-card">
      <div className="dh-audio-head">
        <span className="dh-audio-badge"><Icon name="volume" size={15} /></span>
        <div className="dh-audio-copy">
          <strong title={name}>{name || '已上传音频'}</strong>
          <small>{formatDuration(task.audio_duration_sec ?? 0)}</small>
        </div>
        <button type="button" className="btn btn-sm btn-ghost" disabled={busy !== ''}
                onClick={() => inputRef.current?.click()}>
          更换
        </button>
        {fileInput}
      </div>
      <audio className="dh-audio-player" controls preload="metadata"
             src={digitalHumanAudioUrl(task.id)} />
      <div className="dh-audio-foot">
        <button type="button" className="btn btn-primary" disabled={busy !== ''} onClick={() => void confirm()}>
          {busy === 'confirming'
            ? '处理中…'
            : task.audio_status === 'approved' ? '生成数字人' : '音频没问题，生成数字人'}
        </button>
      </div>
    </section>
  )
}
