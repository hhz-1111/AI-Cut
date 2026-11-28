/** 设置页的状态文案/色调：模型区和 key 区共用（放 .ts 里，别让 .tsx 多导出非组件）。 */

import type { KeyStatus } from '../../api/clientSettings'

export function statusTone(status: KeyStatus): string {
  if (!status.configured) return ''
  return status.from_env ? ' env' : ' ok'
}

export function statusTextOf(status: KeyStatus): string {
  if (!status.configured) return '未配置'
  const hint = status.hint ? ` · ${status.hint}` : ''
  return `已配置${hint}${status.from_env ? ' · 环境变量' : ''}`
}
