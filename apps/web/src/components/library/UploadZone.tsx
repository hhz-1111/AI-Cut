/** 拖/选视频的投放区。弹窗和素材库页面共用这一个。
 *
 * 从 UploadTargetPicker 里拆出来：那边是"选项目+选分类"，新流程不要了
 * （项目由当前页面决定，分类在待确认列表里逐条选），但投放区还得留着。
 */

import { useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { Icon } from '../ui/Icon'

export function UploadZone({ disabled, onFiles, hint }: {
  disabled: boolean
  onFiles: (files: File[]) => void
  hint?: string
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)

  function pick(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? [])
    event.target.value = ''
    if (files.length > 0) onFiles(files)
  }

  function drop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragging(false)
    const files = Array.from(event.dataTransfer.files)
    if (files.length > 0) onFiles(files)
  }

  return (
    <div
      className={`up-zone${dragging ? ' drag' : ''}${disabled ? ' disabled' : ''}`}
      role="button"
      tabIndex={0}
      onClick={() => {
        if (!disabled) inputRef.current?.click()
      }}
      onKeyDown={(event) => {
        if ((event.key === 'Enter' || event.key === ' ') && !disabled) inputRef.current?.click()
      }}
      onDragOver={(event) => {
        event.preventDefault()
        if (!disabled) setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={drop}
    >
      <input ref={inputRef} type="file" accept="video/*" multiple hidden onChange={pick} />
      <div className="uz-ico">
        <Icon name="upload" size={20} />
      </div>
      <b>
        拖视频到这里，或者 <span className="up-link">选择文件</span>
      </b>
      <p>{hint ?? '一次最多 20 条 · 支持 MP4 / MOV / MKV · 会先让 AI 认一遍分类'}</p>
    </div>
  )
}
