import { useEffect } from 'react'
import { AnalysisBubble } from './components/analyze/AnalysisBubble'
import { ErrorBoundary } from './components/ui/ErrorBoundary'
import { ToastHost } from './components/ui/ToastHost'
import { resumePersistedAnalyses } from './lib/analysisTracker'
import { AnalyzePage } from './pages/AnalyzePage'
import { AutoPage } from './pages/AutoPage'
import { DigitalHumanCreatePage } from './pages/DigitalHumanCreatePage'
import { DigitalHumanPage } from './pages/DigitalHumanPage'
import { EditorPage } from './pages/EditorPage'
import { HomePage } from './pages/HomePage'
import { LibraryPage } from './pages/LibraryPage'
import { navigate, parseHash, useRoute, type Route } from './router'

function routeView(route: Route) {
  switch (route.name) {
    case 'home':
      return <HomePage />
    case 'library':
      return <LibraryPage backTo={route.backTo} />
    case 'digitalHuman':
      return <DigitalHumanPage />
    case 'digitalHumanCreate':
      return <DigitalHumanCreatePage />
    case 'analyze':
      return <AnalyzePage projectId={route.projectId} />
    case 'auto':
      return <AutoPage projectId={route.projectId} />
    case 'edit':
      return <EditorPage projectId={route.projectId} />
    default:
      return null
  }
}

/** 换路由时给 ErrorBoundary 一个新 key：上一页的错误不该把新页面继续拦在兜底页。 */
function routeKey(route: Route): string {
  return 'projectId' in route ? `${route.name}:${route.projectId}` : route.name
}

export function App() {
  const route = useRoute()
  // 关窗口时没跑完的分析还记在本地：应用一打开就接回来。
  // 从托盘重新拉起界面时直接进那条片子的分析页（还在跑就显示进度，跑完就是二选一页）。
  useEffect(() => {
    const target = resumePersistedAnalyses()
    // 这个窗口启动时只自动跳一次；标记无论跳没跳都写掉，用户手动回首页后按 F5 不会被拽回去。
    // 从托盘重新拉起界面是新窗口，sessionStorage 是空的，所以照样会跳到分析页。
    const firstOpen = !sessionStorage.getItem('cut.analysis.autoOpened')
    sessionStorage.setItem('cut.analysis.autoOpened', '1')
    if (target && firstOpen && parseHash(window.location.hash).name === 'home') {
      navigate(`#/p/${encodeURIComponent(target)}/analyze`)
    }
  }, [])
  return (
    <>
      <ErrorBoundary key={routeKey(route)}>{routeView(route)}</ErrorBoundary>
      <AnalysisBubble />
      <ToastHost />
    </>
  )
}
