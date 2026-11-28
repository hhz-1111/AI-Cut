/** 本机设置（AI key + 模型服务）。接口只回"填没填 + 尾号"，不回明文。 */

import { ApiError, readErrorText, request } from './http'

export type KeyKind = 'vision' | 'hifly' | 'fish'

export interface KeyStatus {
  configured: boolean
  hint: string
  /** 当前用的是环境变量里那份（界面会说明） */
  from_env: boolean
}

export type KeyStatuses = Record<KeyKind, KeyStatus>

export const KEY_LABELS: Record<KeyKind, string> = {
  vision: '多模态视觉（MiMo）',
  hifly: '飞影数字人',
  fish: 'Fish 音色',
}

export function getKeyStatuses(): Promise<KeyStatuses> {
  return request<KeyStatuses>('/settings/keys')
}

/** 空字符串 = 清掉。 */
export function saveKey(kind: KeyKind, key: string): Promise<KeyStatus> {
  return request<KeyStatus>(`/settings/keys/${kind}`, {
    method: 'PUT',
    body: JSON.stringify({ key }),
  })
}

/* ---------- 模型服务（契约见 .scratch/coordination/llm-settings-contract.md） ---------- */

export type LlmProviderId = 'qwen' | 'mimo'

/** 接口没回来时的兜底显示名（顺序即下拉顺序）。 */
export const LLM_PROVIDER_LABELS: Record<LlmProviderId, string> = {
  qwen: '通义千问',
  mimo: '小米 MiMo',
}

export interface LlmProvider {
  id: LlmProviderId
  label: string
  model: string
  base_url: string
  configured: boolean
  hint: string
  from_env: boolean
}

export interface LlmSettings {
  active: LlmProviderId
  providers: LlmProvider[]
}

export function getLlmSettings(): Promise<LlmSettings> {
  return request<LlmSettings>('/settings/llm')
}

/**
 * 保存接口的返回体契约没写死，这里只确认 HTTP 成功；
 * 界面保存后重新 GET /settings/llm 拿最新状态（active/configured 以后端为准）。
 */
async function putJson(path: string, body: unknown): Promise<void> {
  const response = await fetch(`/api${path}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    throw new ApiError(await readErrorText(await response.text(), response.status), response.status)
  }
}

export function saveLlmActive(provider: LlmProviderId): Promise<void> {
  return putJson('/settings/llm/active', { provider })
}

/** 空字符串 = 清掉。 */
export function saveLlmKey(provider: LlmProviderId, key: string): Promise<void> {
  return putJson(`/settings/llm/${provider}/key`, { key })
}
