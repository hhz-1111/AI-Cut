/** 手写 hash 路由。只有 5 个入口，不值得引 react-router。 */

import { useEffect, useState } from 'react'

export type Route =
  | { name: 'home' }
  | { name: 'library'; backTo?: string }
  | { name: 'digitalHuman' }
  | { name: 'digitalHumanCreate' }
  | { name: 'analyze'; projectId: string }
  | { name: 'auto'; projectId: string }
  | { name: 'edit'; projectId: string }

const PROJECT_ROUTE = /^\/p\/([^/]+)\/(analyze|auto|edit)\/?$/

/** 素材库可以从编辑页带着“返回哪”进来；其它页面不认 query。 */
function libraryRoute(query: string): Route {
  const back = new URLSearchParams(query).get('back') ?? ''
  return {
    name: 'library',
    backTo: back.startsWith('#/') ? back : undefined,
  }
}

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#/, '')
  const [path, query = ''] = raw.split('?')
  if (path === '/library') return libraryRoute(query)
  if (path === '/digital-human') return { name: 'digitalHuman' }
  if (path === '/digital-human/create') return { name: 'digitalHumanCreate' }
  const match = PROJECT_ROUTE.exec(path)
  if (!match) return { name: 'home' }
  const projectId = decodeURIComponent(match[1])
  switch (match[2]) {
    case 'analyze':
      return { name: 'analyze', projectId }
    case 'auto':
      return { name: 'auto', projectId }
    case 'edit':
      return { name: 'edit', projectId }
    default:
      return { name: 'home' }
  }
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash))
  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash))
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return route
}

/** path 以 "#/" 开头，例如 navigate('#/p/abc/analyze')。 */
export function navigate(path: string): void {
  const next = path.startsWith('#') ? path : `#${path}`
  if (window.location.hash === next) return
  window.location.hash = next
}
