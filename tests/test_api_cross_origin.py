"""COOP/COEP 跨源隔离头的灰度开关。

盯三件事：
  1. 默认关：不设 `CUT_COOP_COEP` 时响应里**没有**这两个头，行为与升级前一致；
  2. 打开：静态首页和 API 都带正确值（浏览器看的是 HTML 文档响应）；
  3. 只在生产入口 `create_web_app` 装：`create_app` 的调用方（测试/内部脚本）完全不受影响。

不依赖 npm build：把 `web.WEB_DIST` 指到临时目录里的最小 dist。
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.api import web as web_module
from server.api.web import create_web_app
from server.infra.config import AppConfig

COOP = "cross-origin-opener-policy"
COEP = "cross-origin-embedder-policy"
COOP_VALUE = "same-origin"
COEP_VALUE = "require-corp"


def _config(tmp_path: Path, *, coop: bool) -> AppConfig:
    return AppConfig(projects_dir=tmp_path / "projects",
                     library_dir=tmp_path / "library",
                     output_dir=tmp_path / "output",
                     coop_coep=coop)


@pytest.fixture()
def dist(tmp_path, monkeypatch) -> Path:
    """最小前端产物：一个 index.html 就够静态挂载和首页响应头断言。"""
    folder = tmp_path / "dist"
    folder.mkdir()
    (folder / "index.html").write_text(
        "<!doctype html><html><body>测试前端</body></html>", encoding="utf-8")
    monkeypatch.setattr(web_module, "WEB_DIST", folder)
    return folder


def _web_client(tmp_path, *, coop: bool) -> TestClient:
    # 显式给编码器：这个用例不渲染，也不该因为机器没 GPU/ffmpeg 被探测拖慢
    return TestClient(create_web_app(_config(tmp_path, coop=coop), encoder="libx264"))


class TestConfigSwitch:
    def test_不写环境变量_默认关(self, tmp_path):
        assert AppConfig.load(root=tmp_path, env={}).coop_coep is False

    def test_显式开_识别1_true_on(self, tmp_path):
        for value in ("1", "true", "ON", " on "):
            assert AppConfig.load(
                root=tmp_path, env={"CUT_COOP_COEP": value}).coop_coep is True

    def test_显式关_识别0_false_off(self, tmp_path):
        for value in ("0", "false", "FALSE", "off", " off "):
            assert AppConfig.load(
                root=tmp_path, env={"CUT_COOP_COEP": value}).coop_coep is False

    def test_写歪了按默认关(self, tmp_path):
        assert AppConfig.load(
            root=tmp_path, env={"CUT_COOP_COEP": "yes"}).coop_coep is False


class TestHeadersOff:
    """默认关：一个隔离头都不能出现，否则就不是"行为与现在一致"。"""

    def test_首页没有隔离头(self, dist, tmp_path):
        response = _web_client(tmp_path, coop=False).get("/")

        assert response.status_code == 200
        assert COOP not in response.headers and COEP not in response.headers

    def test_API_没有隔离头(self, tmp_path):
        response = _web_client(tmp_path, coop=False).get("/api/system/health")

        assert response.status_code == 200
        assert COOP not in response.headers and COEP not in response.headers


class TestHeadersOn:
    def test_首页带上跨源隔离头(self, dist, tmp_path):
        response = _web_client(tmp_path, coop=True).get("/")

        assert response.status_code == 200
        assert response.headers[COOP] == COOP_VALUE
        assert response.headers[COEP] == COEP_VALUE
        assert "text/html" in response.headers["content-type"]

    def test_API_也带同样的头(self, tmp_path):
        response = _web_client(tmp_path, coop=True).get("/api/system/health")

        assert response.status_code == 200
        assert response.headers[COOP] == COOP_VALUE
        assert response.headers[COEP] == COEP_VALUE
        assert response.json()["version"]

    def test_404_也带同样的头(self, dist, tmp_path):
        """隔离头对页面里所有导航/资源响应都在，静态 404 也不例外。"""
        response = _web_client(tmp_path, coop=True).get("/不存在的页面")

        assert response.status_code == 404
        assert response.headers[COOP] == COOP_VALUE
        assert response.headers[COEP] == COEP_VALUE


class TestOnlyWebEntry:
    def test_create_app_不装隔离头(self, tmp_path):
        """测试和内部脚本直接用 create_app；浏览器安全策略不该从那里冒出来。"""
        app = create_app(_config(tmp_path, coop=True), encoder="libx264")
        response = TestClient(app).get("/api/system/health")

        assert COOP not in response.headers and COEP not in response.headers
