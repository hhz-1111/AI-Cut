"""跨源隔离响应头（COOP/COEP）的灰度开关。

为什么需要：JASSUB（libass 的 WASM 版）多线程要用 SharedArrayBuffer，而 SAB 只有
**跨源隔离**的页面才拿得到。JASSUB 自己的判断在 `jassub/dist/worker/util.js`：
`THREAD_COUNT = self.crossOriginIsolated ? min(max(1, hardwareConcurrency - 2), 8) : 1`
—— 这两个响应头就是让 `crossOriginIsolated` 变 true 的那一下。

为什么默认关：COEP（require-corp）会拦下所有没带 CORP/CORS 的**跨源**资源。
本仓库的静态资源全在同源 dist 里，理论不受影响；但"理论"不等于实测，
所以先用环境变量 `CUT_COOP_COEP` 灰度，出问题不设它就能回到现在的行为。
"""

COOP_HEADER = "Cross-Origin-Opener-Policy"
COEP_HEADER = "Cross-Origin-Embedder-Policy"
COOP_VALUE = "same-origin"
COEP_VALUE = "require-corp"


def enable_cross_origin_isolation(app) -> None:
    """给应用的所有响应加跨源隔离头。只在灰度开关打开时由 create_web_app 调用。

    用中间件而不是只挂静态文件：隔离判定看的是 HTML 文档，但 API/视频响应带同一对头
    没有副作用，一次覆盖全部路径少一个会漏的面（docs/PERF_OPTIMIZATION_PLAN C4）。
    """

    @app.middleware("http")
    async def _add_isolation_headers(request, call_next):
        response = await call_next(request)
        response.headers[COOP_HEADER] = COOP_VALUE
        response.headers[COEP_HEADER] = COEP_VALUE
        return response
