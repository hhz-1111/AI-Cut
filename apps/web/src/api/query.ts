/** 把查询参数拼到路径上；空查询不加问号。 */

export function withQuery(path: string, query: URLSearchParams): string {
  const text = query.toString()
  return text ? `${path}?${text}` : path
}
