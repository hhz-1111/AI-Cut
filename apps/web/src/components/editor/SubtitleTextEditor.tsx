/** 字幕文本框：选中字幕块后在这里改台词、回车换行。 */

import { useEffect, useRef, useState } from 'react'
import type { SubtitleLine } from '../../api/types'

export interface TextRange { start: number; end: number }

export interface SubtitleTextEditorProps {
  line: SubtitleLine | null
  disabled: boolean
  onTextChange: (lineId: string, text: string) => void
  /** 选中一段字；父级用它决定颜色样式只改这几个字。 */
  onSelectionChange?: (range: TextRange | null) => void
}

export function SubtitleTextEditor(props: SubtitleTextEditorProps) {
  const { line, disabled, onTextChange, onSelectionChange } = props
  const [range, setRange] = useState<TextRange | null>(null)
  const areaRef = useRef<HTMLTextAreaElement | null>(null)
  const changeRef = useRef(onSelectionChange)
  changeRef.current = onSelectionChange
  useEffect(() => { setRange(null); changeRef.current?.(null) }, [line?.id])

  const syncRange = () => {
    const area = areaRef.current
    if (!area) return
    const start = area.selectionStart ?? 0
    const end = area.selectionEnd ?? 0
    const next = start === end ? null : { start, end }
    setRange(next)
    onSelectionChange?.(next)
  }

  if (!line) {
    return <div className="ed-text-editor-empty">先点一条字幕，再改台词</div>
  }
  return (
    <div className="ed-text-editor">
      <textarea
        ref={areaRef}
        className="ed-text-editor-area"
        value={line.text}
        disabled={disabled}
        rows={3}
        spellCheck={false}
        aria-label="字幕台词"
        aria-selected={range !== null}
        onChange={(event) => onTextChange(line.id, event.target.value)}
        onSelect={syncRange}
        onMouseUp={syncRange}
        onKeyUp={syncRange}
      />
    </div>
  )
}
