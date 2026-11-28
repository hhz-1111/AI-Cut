/** 预览字体按需加载：同一字体只请求一次，成功后注册进 document.fonts。 */

import { fontFileUrl } from '../api/client'

const cache = new Map<string, Promise<void>>()

export function ensureFontLoaded(label: string): Promise<void> {
  if (!label) return Promise.resolve()
  const cached = cache.get(label)
  if (cached) return cached
  const promise = new FontFace(label, `url("${fontFileUrl(label)}")`).load()
    .then((font) => {
      document.fonts.add(font)
    })
    .catch((exc) => {
      cache.delete(label)
      throw exc
    })
  cache.set(label, promise)
  return promise
}
