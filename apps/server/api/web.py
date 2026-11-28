"""伺服前端构建产物。

开发时前端跑在 Vite 自己的服务器上（5173），接口靠代理转给后端；
出成品时前端 `npm run build` 出 `apps/web/dist`，由后端直接伺服 ——
一个进程搞定，用户不用开两个窗口（蓝图 D6 就是这么定的）。

**挂载顺序有讲究**：静态挂载必须放在所有接口后面。挂到 "/" 上的话，
它会匹配一切路径，先挂就把 /api 全吃掉了。
"""

from pathlib import Path

from .app import create_app
from .cross_origin import enable_cross_origin_isolation

# apps/server/api/web.py → 退三层到 apps，再进 web/dist
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def create_web_app(config=None, repository=None, encoder: str | None = None):
    """建应用，并且把前端也带上（前端构建过的话）。

    COOP/COEP 只在生产入口装：`create_app` 还被测试和内部脚本直接用，
    那边不该被浏览器安全策略影响；开关关着时这里一行都不执行。
    """
    app = create_app(config, repository, encoder)
    if app.state.config.coop_coep:
        enable_cross_origin_isolation(app)
    dist = Path(WEB_DIST)

    if not dist.is_dir():
        # 没构建过就只提供接口。不报错 —— 光用接口也是正常用法。
        return app

    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=str(dist), html=True), name="web")
    return app
