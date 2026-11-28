/**
 * 右栏第三个 tab「音乐库」：子分类 音乐 / 音效，每行 = 试听 + 曲名 + 时长 + 「+」。
 * 「+」把音频加到播放头位置的对应轨，也可以整行拖到时间轴对应的轨上。
 * 不放波形、不放 BPM、不搞底部「导入/加到BGM轨」按钮（用户明确不要）。
 * 用户自己传 mp3：拖文件进这个面板，或点「上传音乐」。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { listAudioLibrary, uploadAudioFile } from '../../api/clientAudio'
import type { AudioLibraryItem } from '../../api/typesAudio'
import { formatAudioSec, kindOfAudioItem } from '../../api/typesAudio'
import { describeError } from '../../lib/errors'
import { toast } from '../../lib/toast'
import { Icon } from '../ui/Icon'
import { useEditorAudio } from './useEditorAudio'

const DRAG_TYPE = 'application/x-cut-audio'

export function MusicLibraryPanel() {
  const audio = useEditorAudio()
  const [category, setCategory] = useState<'music' | 'sfx'>('music')
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<AudioLibraryItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [uploading, setUploading] = useState(false)
  const [playingId, setPlayingId] = useState('')
  const auditionRef = useRef<HTMLAudioElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const body = await listAudioLibrary(audio.fpsText, category)
      setItems(body.items)
    } catch (exc) {
      setError(describeError(exc))
    } finally {
      setLoading(false)
    }
  }, [audio.fpsText, category])

  useEffect(() => {
    setPlayingId('')
    auditionRef.current?.pause()
    void load()
  }, [load])

  useEffect(() => () => auditionRef.current?.pause(), [])

  const kind = category === 'music' ? 'bgm' : 'sfx'
  const keyword = query.trim()
  const shown = keyword
    ? items.filter((item) => `${item.title} ${item.filename}`.includes(keyword))
    : items

  const togglePlay = (item: AudioLibraryItem) => {
    const el = auditionRef.current
    if (!el) return
    if (playingId === item.asset_id) {
      el.pause()
      setPlayingId('')
      return
    }
    el.src = item.url
    setPlayingId(item.asset_id)
    void el.play().catch(() => setPlayingId(''))
  }

  const uploadFiles = async (files: File[]) => {
    if (files.length === 0) return
    const categoryName = category === 'music' ? '音乐' : '音效'
    setUploading(true)
    setError('')
    try {
      for (const file of files) await uploadAudioFile(file, categoryName)
      toast('ok', `已上传 ${files.length} 个音频`)
      await load()
    } catch (exc) {
      const message = describeError(exc)
      setError(message)
      toast('error', message)
    } finally {
      setUploading(false)
    }
  }

  const row = (item: AudioLibraryItem) => (
    <div
      key={item.asset_id}
      className={playingId === item.asset_id ? 'ed-audio-row playing' : 'ed-audio-row'}
      draggable
      onDragStart={(event) => {
        event.dataTransfer.setData(DRAG_TYPE, JSON.stringify(item))
        event.dataTransfer.effectAllowed = 'copy'
        audio.beginLibraryDrag(kind)
      }}
      onDragEnd={audio.endLibraryDrag}
    >
      <button
        type="button"
        className="ed-audio-row-play"
        aria-label={playingId === item.asset_id ? '暂停试听' : '试听'}
        onClick={() => togglePlay(item)}
      >
        <Icon name={playingId === item.asset_id ? 'pause' : 'play'} size={13} />
      </button>
      <span className="ed-audio-row-title" title={item.filename}>{item.title}</span>
      {item.tags.length > 0 && <span className="ed-audio-row-tag">{item.tags[0]}</span>}
      <span className="ed-audio-row-dur">{formatAudioSec(item.duration_sec)}</span>
      <button
        type="button"
        className="ed-audio-row-add"
        title="加到播放头位置的轨道"
        aria-label="加到轨道"
        onClick={() => audio.addClip(item, kindOfAudioItem(item), audio.playheadFrame)}
      >
        <Icon name="plus" size={13} />
      </button>
    </div>
  )

  return (
    <div
      className="ed-music-panel"
      onDragOver={(event) => {
        if (event.dataTransfer.types.includes('Files')) event.preventDefault()
      }}
      onDrop={(event) => {
        if (event.dataTransfer.files.length === 0) return
        event.preventDefault()
        void uploadFiles(Array.from(event.dataTransfer.files))
      }}
    >
      <div className="ed-music-switch">
        <button type="button" className={category === 'music' ? 'on' : ''}
          onClick={() => setCategory('music')}>音乐</button>
        <button type="button" className={category === 'sfx' ? 'on' : ''}
          onClick={() => setCategory('sfx')}>音效</button>
      </div>
      <label className="ed-music-search">
        <Icon name="search" size={13} />
        <input
          value={query}
          placeholder="搜曲名 / 情绪"
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>
      <div className="ed-music-list">
        {loading && <p className="ed-music-empty">加载中…</p>}
        {!loading && error && <p className="ed-music-empty error">{error}</p>}
        {!loading && !error && shown.length === 0 && (
          <p className="ed-music-empty">
            {keyword ? '没搜到这条音频' : `还没有${category === 'music' ? '音乐' : '音效'}，传一个 mp3 进来`}
          </p>
        )}
        {!loading && shown.map(row)}
      </div>
      <div className="ed-music-foot">
        <button type="button" className="ed-music-upload" disabled={uploading}
          onClick={() => fileRef.current?.click()}>
          <Icon name="upload" size={13} />
          {uploading ? '上传中…' : category === 'music' ? '上传音乐' : '上传音效'}
        </button>
        <span>也可以把 mp3 拖进这个面板</span>
        <input
          ref={fileRef}
          type="file"
          accept="audio/*"
          multiple
          hidden
          onChange={(event) => {
            void uploadFiles(Array.from(event.target.files ?? []))
            event.target.value = ''
          }}
        />
      </div>
      <audio ref={auditionRef} onEnded={() => setPlayingId('')} />
    </div>
  )
}
