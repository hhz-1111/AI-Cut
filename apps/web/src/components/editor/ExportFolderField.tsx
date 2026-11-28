/** 保存文件夹：输入框直接编辑 + 「浏览…」在页面里选（中文、置顶），不弹系统对话框。
 *
 * 系统选择框会跑到浏览器后面、语言跟 Windows 走（用户 2026-11-05 反馈），
 * 所以换成自己在页面最上层画的中文文件夹浏览器。
 */

import { useMemo, useState } from 'react'
import { Icon } from '../ui/Icon'
import { FolderPicker } from './FolderPicker'
import { folderLabel, recentFolders, rememberFolder } from './exportModel'

export interface ExportFolderFieldProps {
  value: string
  defaultFolder: string
  /** 这个工程上一次导出用的文件夹；有值就优先从它打开。 */
  lastFolder: string
  error: string
  onChange: (folder: string) => void
}

function RecentChips(props: { value: string; defaultFolder: string; onChange: (folder: string) => void }) {
  const recents = useMemo(() => recentFolders(), [])
  const others = recents.filter((folder) => folder !== props.value)
  const showDefault = Boolean(props.defaultFolder) && props.defaultFolder !== props.value
  if (!showDefault && others.length === 0) return null
  return (
    <div className="exp-chips">
      {showDefault && (
        <button type="button" className="exp-chip" onClick={() => props.onChange(props.defaultFolder)}>
          <Icon name="folder" size={12} />
          工程成片目录
        </button>
      )}
      {others.slice(0, 3).map((folder) => (
        <button
          key={folder}
          type="button"
          className="exp-chip"
          title={folder}
          onClick={() => props.onChange(folder)}
        >
          {folderLabel(folder)}
        </button>
      ))}
    </div>
  )
}

export function ExportFolderField(props: ExportFolderFieldProps) {
  const [pickerOpen, setPickerOpen] = useState(false)
  const [pickerStart, setPickerStart] = useState('')

  function picked(path: string) {
    props.onChange(path)
    rememberFolder(path)
  }

  /** 浏览器从哪一层打开：
   *  · 这个工程以前导出过 → 上次导出的文件夹；
   *  · 用户手填/选过的路径（不是工程默认目录）→ 就停在那；
   *  · 第一次、又没导过片 → 最外层（本地磁盘 C/D/桌面/下载/文档），和参考图一致。
   */
  function openPicker() {
    const value = props.value.trim()
    const last = props.lastFolder.trim()
    const chosen = value && value !== props.defaultFolder ? value : ''
    setPickerStart(chosen || last)
    setPickerOpen(true)
  }

  return (
    <div className="exp-field">
      <div className="exp-field-head">
        <span className="exp-label">保存到</span>
        <span className="exp-field-aside">成片会复制一份到你选的文件夹</span>
      </div>
      <div className="exp-folder-row">
        <label className="exp-folder-edit">
          <Icon name="folder" size={15} />
          <input
            value={props.value}
            spellCheck={false}
            placeholder="点这里直接输入完整路径，或点「浏览…」选本机文件夹"
            onChange={(event) => props.onChange(event.target.value)}
            aria-label="保存文件夹完整路径"
          />
        </label>
        <button
          type="button"
          className="exp-browse"
          onClick={openPicker}
          title="在页面里选择本机文件夹（不会弹到浏览器后面）"
        >
          <Icon name="folder" size={14} />
          浏览…
        </button>
      </div>
      {props.error && <p className="exp-error">{props.error}</p>}
      <RecentChips
        key={props.value}
        value={props.value}
        defaultFolder={props.defaultFolder}
        onChange={props.onChange}
      />
      <FolderPicker
        open={pickerOpen}
        initialPath={pickerStart}
        onPick={picked}
        onClose={() => setPickerOpen(false)}
      />
    </div>
  )
}
