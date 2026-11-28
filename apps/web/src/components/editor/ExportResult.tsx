/** 导出结果态：视频预览 + 文件卡 + 导出位置 + 下载/再导一次。 */

import { outputUrl } from '../../api/client'
import type { RenderResult } from '../../api/types'
import { formatBytes, formatTimecode, framesToSec, parseFps } from '../../lib/format'
import { Icon } from '../ui/Icon'
import { withMp4 } from './exportModel'

export interface ExportResultProps {
  projectId: string
  fps: number
  mode: 'export' | 'preview'
  result: RenderResult
  onAgain: () => void
}

function FileRows(props: { result: RenderResult; fps: number }) {
  const { result } = props
  // 成片帧数是输出帧率下的真实帧数：显示时长必须用成片 fps（换 25/60 时才对）。
  const fps = result.fps ? parseFps(result.fps) : props.fps
  const name = result.export?.filename || withMp4(result.filename || '成片')
  const rows = [
    { key: 'name', icon: 'film', label: '文件名', value: name },
    { key: 'size', icon: 'expand', label: '文件大小', value: formatBytes(result.size_bytes) },
    {
      key: 'frames',
      icon: 'clock',
      label: '总时长',
      value: `${result.frames} 帧 · ${formatTimecode(framesToSec(result.frames, fps))}`,
    },
    {
      key: 'elapsed',
      icon: 'refresh',
      label: '渲染耗时',
      value: result.elapsed_sec > 0 ? `${result.elapsed_sec.toFixed(1)}s` : '沿用上次',
    },
    { key: 'canvas', icon: 'expand', label: '画布', value: `${result.canvas.w}×${result.canvas.h}` },
  ] as const
  return (
    <div className="exp-file-card">
      {rows.map((row) => (
        <div className="exp-file-row" key={row.key}>
          <Icon name={row.icon} size={15} />
          <span>{row.label}</span>
          <strong title={row.value}>{row.value}</strong>
        </div>
      ))}
    </div>
  )
}

function ExportLocation({ result }: { result: RenderResult }) {
  const info = result.export
  if (!info) {
    return (
      <div className="exp-location muted">
        <Icon name="info" size={15} />
        <span>工程目录里保留了一份成片；这次没有另外导出到文件夹。</span>
      </div>
    )
  }
  return (
    <div className="exp-location">
      <span className="exp-loc-ico">
        <Icon name="folder" size={16} />
      </span>
      <span className="exp-loc-text">
        <small>已导出到</small>
        <strong title={info.path}>{info.path}</strong>
        {info.renamed && <em>目标文件夹已有同名文件，已自动改名，没覆盖旧文件</em>}
      </span>
    </div>
  )
}

export function ExportResult(props: ExportResultProps) {
  const { result, projectId, fps, mode } = props
  const name = result.export?.filename || withMp4(result.filename || '成片')
  return (
    <div className="exp-result">
      <video className="exp-video" controls src={outputUrl(projectId)} />
      <FileRows result={result} fps={fps} />
      <ExportLocation result={result} />
      {result.warnings.length > 0 && (
        <div className="exp-notes">
          {result.warnings.map((warning) => (
            <p key={warning}>
              <Icon name="info" size={13} />
              {warning}
            </p>
          ))}
        </div>
      )}
      <div className="exp-result-actions">
        <a className="btn btn-primary" href={outputUrl(projectId)} download={name}>
          <Icon name="download" />
          下载视频
        </a>
        {mode === 'export' && (
          <button type="button" className="btn" onClick={props.onAgain}>
            <Icon name="refresh" />
            再导一次
          </button>
        )}
      </div>
    </div>
  )
}
