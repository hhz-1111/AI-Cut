/** 数字人首页/任务卡共用的小工具。 */

import type { DigitalHumanMode } from '../../api/clientDigitalHuman'
import { pad2 } from '../../lib/format'

const AVATAR_GRADIENTS = [
  'linear-gradient(150deg,#f7e6d6,#eed2ba)',
  'linear-gradient(150deg,#e7f0e1,#d3e4c9)',
  'linear-gradient(150deg,#efe4f4,#dfd0ea)',
  'linear-gradient(150deg,#e4eaf3,#d2dbe9)',
  'linear-gradient(150deg,#f4e8e0,#e6d3c5)',
]

export const MODE_LABEL: Record<DigitalHumanMode, string> = {
  text: '文本驱动', audio: '音频驱动', import: '导入视频',
}

export function gradientOf(seed: string): string {
  let hash = 0
  for (let index = 0; index < seed.length; index += 1) {
    hash = (hash * 31 + seed.charCodeAt(index)) >>> 0
  }
  return AVATAR_GRADIENTS[hash % AVATAR_GRADIENTS.length]
}

export function stampOf(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const day = `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
  return `${day} ${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

export function createHref(
  avatarId: string,
  title: string,
  taskId = '',
  coverUrl = '',
): string {
  const task = taskId ? `&task=${encodeURIComponent(taskId)}` : ''
  const cover = coverUrl ? `&cover=${encodeURIComponent(coverUrl)}` : ''
  return `#/digital-human/create?avatar=${encodeURIComponent(avatarId)}`
    + `&title=${encodeURIComponent(title)}${task}${cover}`
}
