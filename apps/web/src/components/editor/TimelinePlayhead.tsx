/** 播放头：细线本身让位给轨道手势，外面包一条更宽的透明拖拽区，四轨都能拖着走。 */

import { useRef, type PointerEvent } from 'react'
import { snapFrameTo, type SnapTarget } from './stripModel'

export interface TimelinePlayheadProps {
  leftPercent: number
  frameAtClientX: (clientX: number) => number
  snapTargets?: SnapTarget[]
  snapThresholdFrames?: number
  onSnapFrame?: (frame: number | null) => void
  onSeekFrame: (frame: number) => void
}

export function TimelinePlayhead(props: TimelinePlayheadProps) {
  const scrubbing = useRef(false)

  const seek = (event: PointerEvent<HTMLSpanElement>) => {
    const raw = props.frameAtClientX(event.clientX)
    const hit = snapFrameTo(raw, props.snapTargets ?? [], props.snapThresholdFrames ?? 0)
    props.onSnapFrame?.(hit.hit ? hit.frame : null)
    props.onSeekFrame(hit.frame)
  }

  return (
    <span className="ed-playhead" style={{ left: `${props.leftPercent}%` }} aria-hidden="true">
      <span
        className="ed-playhead-grip"
        title="拖动播放头"
        onPointerDown={(event) => {
          event.preventDefault()
          event.stopPropagation()
          scrubbing.current = true
          event.currentTarget.setPointerCapture(event.pointerId)
          seek(event)
        }}
        onPointerMove={(event) => {
          if (!scrubbing.current) return
          event.stopPropagation()
          seek(event)
        }}
        onPointerUp={(event) => {
          scrubbing.current = false
          props.onSnapFrame?.(null)
          event.stopPropagation()
          event.currentTarget.releasePointerCapture(event.pointerId)
        }}
        onPointerCancel={() => {
          scrubbing.current = false
          props.onSnapFrame?.(null)
        }}
      />
    </span>
  )
}
