/**
 * 渲染兜底：组件树里抛错时 React 会卸载整棵树，不包一层就是整页白屏。
 *
 * 注意这里只兜渲染错误（事件回调里的异常不走 ErrorBoundary）；错误本身必须
 * `console.error` 出去，别让兜底页把排查现场吞了。
 */

import { Component, type ErrorInfo, type ReactNode } from 'react'

interface ErrorBoundaryProps {
  children: ReactNode
}

interface ErrorBoundaryState {
  error: Error | null
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('页面渲染出错：', error, info.componentStack)
  }

  private retry = (): void => {
    this.setState({ error: null })
  }

  render(): ReactNode {
    const { error } = this.state
    if (!error) return this.props.children
    return (
      <div style={{ padding: '80px 24px', textAlign: 'center', color: '#3b3f4a' }}>
        <h2 style={{ margin: '0 0 10px', fontSize: 20 }}>页面出错了</h2>
        <p style={{ margin: '0 0 18px', color: '#7b8291', fontSize: 13.5 }}>
          这个界面没能画出来，刚才的改动可能没有保存。可以先点重试，还不行就刷新页面。
        </p>
        <button type="button" className="btn btn-primary" onClick={this.retry}>重试</button>
        <pre style={{
          margin: '22px auto 0', maxWidth: 640, overflow: 'auto',
          color: '#9aa1ae', fontSize: 12, textAlign: 'left', whiteSpace: 'pre-wrap',
        }}>{error.message}</pre>
      </div>
    )
  }
}
