/** 时间轴左边的轨头列（120px）：六轨名字 + 原声/BGM/音效三条各一个静音按钮。
 *  行高和轨道一一对应（同一套 CSS 变量）；BGM/音效没内容时不渲染那一行，和轨道一起折叠。 */

import { Icon } from '../ui/Icon'
import { useEditorAudio } from './useEditorAudio'

interface TrackRow {
  key: string
  label: string
  height: string
  mute: 'source' | 'bgm' | 'sfx' | null
}

function muteTitle(kind: 'source' | 'bgm' | 'sfx', muted: boolean): string {
  if (kind === 'source') return muted ? '打开成片原声' : '静音成片原声'
  return muted ? `取消${kind === 'bgm' ? ' BGM ' : '音效'}轨静音` : `${kind === 'bgm' ? 'BGM' : '音效'}轨静音`
}

export function TimelineTrackIcons() {
  const audio = useEditorAudio()
  const hasBgm = audio.tracks.some((track) => track.kind === 'bgm') || audio.libraryDrag === 'bgm'
  const hasSfx = audio.tracks.some((track) => track.kind === 'sfx') || audio.libraryDrag === 'sfx'
  const rows: TrackRow[] = [
    { key: 'subtitle', label: '字幕', height: 'var(--tl-sub-h)', mute: null },
    { key: 'broll', label: '空镜', height: 'var(--tl-broll-h)', mute: null },
    { key: 'source', label: '原片', height: 'var(--tl-source-h)', mute: null },
    { key: 'voice', label: '原声', height: 'var(--tl-voice-h)', mute: 'source' },
  ]
  if (hasBgm) rows.push({ key: 'bgm', label: 'BGM', height: 'var(--tl-bgm-h)', mute: 'bgm' })
  if (hasSfx) rows.push({ key: 'sfx', label: '音效', height: 'var(--tl-sfx-h)', mute: 'sfx' })

  return (
    <div className="ed-tl-icons">
      <span className="ed-tl-icons-ruler" />
      {rows.map((row) => (
        <div key={row.key} className="ed-tl-track-icon" style={{ height: row.height }}>
          <span className="ed-tl-track-name">{row.label}</span>
          {row.mute && (
            <button
              type="button"
              className={audio.muted[row.mute] ? 'ed-tl-mute off' : 'ed-tl-mute'}
              title={muteTitle(row.mute, audio.muted[row.mute])}
              aria-label={muteTitle(row.mute, audio.muted[row.mute])}
              aria-pressed={audio.muted[row.mute]}
              onClick={() => audio.toggleMute(row.mute as 'source' | 'bgm' | 'sfx')}
            >
              <Icon name="volume" size={12} />
            </button>
          )}
        </div>
      ))}
    </div>
  )
}
