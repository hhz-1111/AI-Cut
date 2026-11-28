"""批量缩略图拼图端点：结构、缓存、单项失败、参数与上限。"""

import json
from pathlib import Path
from urllib.parse import quote

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.api import routes_media_sprite
from server.infra.config import AppConfig

SOURCE_NAME = "源片.mp4"


@pytest.fixture()
def app(tmp_path):
    return create_app(AppConfig(
        projects_dir=tmp_path / "projects", library_dir=tmp_path / "library",
        output_dir=tmp_path / "output"))


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def asset_id(client, clip_factory) -> str:
    data = clip_factory(SOURCE_NAME, "FFCC00", 45).read_bytes()
    response = client.post("/api/sources/upload",
                           files={"file": (SOURCE_NAME, data, "video/mp4")})
    assert response.status_code == 201, response.text
    return response.json()["asset_id"]


def _url(asset_id: str) -> str:
    return "/api/media/" + quote(asset_id) + "/sprite"


def _decode(response) -> np.ndarray:
    image = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)
    assert image is not None, "响应不是能解码的图片"
    return image


def _sprite_files(app) -> list[Path]:
    folder = app.state.config.workspace_dir / "sprites"
    return sorted(folder.glob("*.jpg")) if folder.is_dir() else []


class TestSpriteStructure:
    def test_按_count_拼成一张横图(self, app, client, asset_id):
        response = client.get(_url(asset_id), params={
            "count": 6, "width": 96, "height": 54, "to_sec": 1.2})

        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "image/jpeg"
        assert response.content[:2] == b"\xff\xd8"
        image = _decode(response)
        assert image.shape[:2] == (54, 96 * 6)
        assert response.headers["x-sprite-tiles"] == "6"
        assert "x-sprite-missing" not in response.headers
        assert response.headers["x-sprite-mode"] == "single-pass"
        assert len(_sprite_files(app)) == 1

    def test_指定_times_抽的就是那几个点(self, client, asset_id):
        response = client.get(_url(asset_id), params={
            "times": "0.2,0.5,1.0", "width": 64, "height": 64, "to_sec": 1.2})

        assert response.status_code == 200, response.text
        image = _decode(response)
        assert image.shape[:2] == (64, 64 * 3)
        assert response.headers["x-sprite-mode"] == "composite"

    def test_第二次请求命中缓存_不再抽帧(self, client, asset_id, monkeypatch):
        params = {"count": 4, "width": 80, "height": 45, "to_sec": 1.2}
        first = client.get(_url(asset_id), params=params)
        assert first.status_code == 200

        def boom(*args, **kwargs):
            raise AssertionError("缓存命中不应该再生成")

        monkeypatch.setattr(routes_media_sprite, "_one_pass", boom)
        monkeypatch.setattr(routes_media_sprite, "_load_tile", boom)
        second = client.get(_url(asset_id), params=params)

        assert second.status_code == 200
        assert second.content == first.content
        assert second.headers["x-sprite-mode"] == "single-pass"


class TestSpriteQuota:
    def test_格数超过上限(self, client, asset_id):
        response = client.get(_url(asset_id), params={
            "count": routes_media_sprite.SPRITE_MAX_TILES + 1})

        assert response.status_code == 422

    def test_总像素超过上限(self, client, asset_id):
        response = client.get(_url(asset_id), params={
            "count": 80, "width": 320, "height": 320})

        assert response.status_code == 422
        assert "太大" in response.json()["detail"]

    def test_尺寸超范围(self, client, asset_id):
        assert client.get(_url(asset_id), params={
            "count": 2, "width": 999}).status_code == 422

    def test_素材不存在给_404(self, client):
        assert client.get("/api/media/没有这个素材/sprite",
                          params={"count": 2}).status_code == 404


class TestSpriteParams:
    def test_空时间点列表给_422(self, client, asset_id):
        response = client.get(_url(asset_id), params={"times": ""})

        assert response.status_code == 422
        assert "不能为空" in response.json()["detail"]

    def test_时间点看不懂给_422(self, client, asset_id):
        response = client.get(_url(asset_id), params={"times": "0.5,坏"})

        assert response.status_code == 422
        assert "看不懂" in response.json()["detail"]

    def test_count_和_times_只能给一个(self, client, asset_id):
        response = client.get(_url(asset_id),
                              params={"count": 2, "times": "0.5"})

        assert response.status_code == 422

    def test_两个都不给(self, client, asset_id):
        assert client.get(_url(asset_id)).status_code == 422

    def test_时间范围反了(self, client, asset_id):
        response = client.get(_url(asset_id), params={
            "count": 2, "from_sec": 1.2, "to_sec": 0.2})

        assert response.status_code == 422


class TestSpritePartialFailure:
    def test_单格抽不出来画灰块_不拖垮整批(self, client, asset_id, monkeypatch):
        monkeypatch.setattr(routes_media_sprite, "_one_pass",
                            lambda *args, **kwargs: False)
        real_load = routes_media_sprite._load_tile

        def broken(workspace, entry, content_hash, t_sec, width, height):
            if abs(t_sec - 0.6) < 1e-6:
                return None
            return real_load(workspace, entry, content_hash, t_sec, width, height)

        monkeypatch.setattr(routes_media_sprite, "_load_tile", broken)
        response = client.get(_url(asset_id), params={
            "count": 3, "width": 64, "height": 64, "to_sec": 1.2})

        assert response.status_code == 200, response.text
        assert response.headers["x-sprite-mode"] == "composite"
        assert response.headers["x-sprite-missing"] == "1"
        image = _decode(response)
        placeholder = image[5:20, 64 + 5:64 + 20]
        assert int(placeholder.max()) < 48, "缺的那格应该是深灰块"

    def test_缺格信息跟着缓存走(self, client, asset_id, app, monkeypatch):
        monkeypatch.setattr(routes_media_sprite, "_one_pass",
                            lambda *args, **kwargs: False)
        params = {"times": "0.1,0.2", "width": 48, "height": 48}
        first = client.get(_url(asset_id), params=params)
        assert first.status_code == 200
        assert first.headers.get("x-sprite-missing") is None or \
            first.headers["x-sprite-missing"] == ""
        sidecars = list((app.state.config.workspace_dir / "sprites").glob("*.json"))
        assert sidecars
        payload = json.loads(sidecars[0].read_text(encoding="utf-8"))
        assert payload["mode"] == "composite"
