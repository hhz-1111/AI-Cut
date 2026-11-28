/** SRT 文本解码：优先 UTF-8，失败再试 GBK，最后退回宽松 UTF-8。 */

export function decodeSrt(buffer: ArrayBuffer): string {
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(buffer)
  } catch {
    // 不是严格 UTF-8，按国内常见 GBK 再试
  }
  try {
    return new TextDecoder('gbk').decode(buffer)
  } catch {
    return new TextDecoder('utf-8').decode(buffer)
  }
}

/** 空内容/整份乱码时给中文提示；正常返回 null。 */
export function srtTextError(text: string): string | null {
  if (!text.trim()) return '这个 SRT 文件是空的'
  if (text.includes('\uFFFD')) {
    return '这个 SRT 文件的编码读不出来，请换 UTF-8 或 GBK 编码再试'
  }
  const controls = text.match(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g) ?? []
  if (controls.length > 0 && controls.length / text.length > 0.1) {
    return '这个 SRT 文件内容像乱码，请检查文件是否损坏'
  }
  return null
}
