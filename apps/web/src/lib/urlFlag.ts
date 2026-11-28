/**
 * 从「URL 参数 > localStorage」读一个值，默认值由调用方给。
 *
 * 两处开关（预览画质、GPU 特效）之前各写了一遍同样的优先级：
 * URL 是临时覆盖（测试/排障），localStorage 是用户显式选择；非法值都当没写、继续下一级。
 */
export function readUrlOrStored<T>(key: string,
                                   parse: (raw: string | null) => T | null): T | null {
  if (typeof window === 'undefined') return null
  const fromUrl = parse(new URLSearchParams(window.location.search).get(key))
  if (fromUrl !== null) return fromUrl
  return parse(window.localStorage.getItem(key))
}
