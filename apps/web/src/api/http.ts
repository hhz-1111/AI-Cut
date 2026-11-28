/** HTTP 底座：JSON/文本请求、后端中文错误的统一转换。 */

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
  })
  if (!response.ok) {
    throw new ApiError(await readError(response), response.status)
  }
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

/** 文件类接口（如 SRT 导出）用：只拿文本，不解析 JSON。 */
export async function requestText(path: string, init?: RequestInit): Promise<string> {
  const response = await fetch(`/api${path}`, init)
  if (!response.ok) {
    throw new ApiError(await readError(response), response.status)
  }
  return response.text()
}

/** 后端的报错有两种形状：字符串 detail，或者 {detail: {error, ...}}。 */
async function readError(response: Response): Promise<string> {
  return readErrorText(await response.text(), response.status)
}

export function readErrorText(text: string, status: number): string {
  try {
    const detail = JSON.parse(text)?.detail
    if (typeof detail === 'string') return detail
    if (detail?.error) return String(detail.error)
  } catch {
    // 后端没回 JSON（比如网关挂了），下面用状态码兜底。
  }
  return `请求失败（HTTP ${status}）`
}
