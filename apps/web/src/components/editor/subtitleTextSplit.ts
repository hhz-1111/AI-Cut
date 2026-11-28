/** 按光标比例把一行字幕文字切两半（优先标点/空格附近，中文没空格就取中点）。 */

const SPLIT_LOOKAROUND = 6
const BREAK_CHARS = '，。、；：！？,.!?;: '

function isBreakChar(value: string | undefined): boolean {
  return Boolean(value) && BREAK_CHARS.includes(value as string)
}

export function splitTextAt(text: string, ratio: number): [string, string] {
  if (!text) return ['', '']
  if (text.length < 2) return [text, '']
  const target = Math.max(1, Math.min(text.length - 1, Math.round(text.length * ratio)))
  let cut = target
  for (let offset = 0; offset <= SPLIT_LOOKAROUND; offset += 1) {
    const hit = [target - offset, target + offset].find(
      (pos) => pos > 0 && pos < text.length && (isBreakChar(text[pos - 1]) || text[pos] === ' '),
    )
    if (hit !== undefined) {
      cut = hit
      break
    }
  }
  const left = text.slice(0, cut).trim()
  const right = text.slice(cut).trim()
  // 全是空格等极端情况：退回原比例硬切，保证不丢字
  return left && right ? [left, right] : [text.slice(0, target), text.slice(target)]
}
