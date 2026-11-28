/** 浏览器端下载文本文件（SRT 导出用）。 */

export function downloadText(filename: string, text: string): void {
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

/** SRT 文件名：工程标题去掉文件名非法字符，空标题用 projectId 兜底。 */
export function srtFilename(title: string, fallback: string): string {
  const clean = (title || '').trim().replace(/[\\/:*?"<>|]/g, '_')
  return `${clean || fallback}.srt`
}
