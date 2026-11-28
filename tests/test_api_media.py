"""媒体文件接口：源片上传、原文件流、抽帧缩略图、路径穿越防线。"""

from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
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
def clip(clip_factory) -> bytes:
    return clip_factory(SOURCE_NAME, "FFCC00", 30).read_bytes()


def _upload_source(client, data: bytes, name: str = SOURCE_NAME):
    return client.post("/api/sources/upload",
                       files={"file": (name, data, "video/mp4")})


def _url(asset_id: str, tail: str = "") -> str:
    return "/api/media/" + quote(asset_id) + tail


class TestUploadSource:
    def test_返回旧_MediaAssetResponse_形状(self, app, client, clip):
        response = _upload_source(client, clip)

        assert response.status_code == 201
        body = response.json()
        old_fields = {"asset_id", "filename", "width", "height", "fps", "frames",
                      "duration_sec", "has_audio", "project", "category",
                      "category_short", "is_material", "content_hash", "profiled",
                      "used_elsewhere"}
        assert old_fields <= set(body)
        assert body["asset_id"] == "上传/源片"
        assert body["is_material"] is False
        assert body["width"] == 240 and body["height"] == 320
        assert (app.state.config.library_dir / "上传" / SOURCE_NAME).is_file()

    def test_同名加编号(self, client, clip):
        _upload_source(client, clip)

        assert _upload_source(client, clip).json()["filename"] == "源片 (2).mp4"

    def test_不是视频给_422_并且不留文件(self, client, app):
        response = _upload_source(client, b"not a video", name="假的.mp4")

        assert response.status_code == 422
        assert list((app.state.config.library_dir / "上传").glob("*")) == []


class TestFileStream:
    def test_吐出原文件(self, client, clip):
        asset_id = _upload_source(client, clip).json()["asset_id"]

        response = client.get(_url(asset_id, "/file"))

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("video/mp4")
        assert response.content == clip

    def test_找不到的素材给_404(self, client):
        assert client.get("/api/media/没有/file").status_code == 404

    def test_未知预览档位给_422(self, client, clip):
        asset_id = _upload_source(client, clip).json()["asset_id"]

        response = client.get(_url(asset_id, "/file"), params={"profile": "999p"})

        assert response.status_code == 422

    def test_1080p直通原文件_不落代理(self, client, app, clip):
        asset_id = _upload_source(client, clip).json()["asset_id"]

        response = client.get(_url(asset_id, "/file"), params={"profile": "1080p"})

        assert response.status_code == 200
        assert response.content == clip
        cache = app.state.config.workspace_dir / "cache" / "preview_proxy"
        assert not cache.exists() or not list(cache.glob("*.mp4"))

    def test_manifest_指向库外要被拒(self, client, app, tmp_path):
        outside = tmp_path / "outside.mp4"
        outside.write_bytes(b"outside")
        (app.state.config.library_dir / "manifest.json").write_text(
            '{"evil": "../outside.mp4"}', encoding="utf-8")

        response = client.get("/api/media/evil/file")

        assert response.status_code == 404
        assert "素材库范围" in response.json()["detail"]


class TestThumb:
    def test_抽出_jpeg_并缓存(self, client, app, clip):
        asset_id = _upload_source(client, clip).json()["asset_id"]

        first = client.get(_url(asset_id, "/thumb"), params={"width": 160})
        second = client.get(_url(asset_id, "/thumb"), params={"width": 160})

        assert first.status_code == 200
        assert first.headers["content-type"] == "image/jpeg"
        assert first.content[:2] == b"\xff\xd8"
        assert first.content == second.content
        thumbs = list((app.state.config.workspace_dir / "thumbs").glob("*.jpg"))
        assert len(thumbs) == 1

    def test_时间超出时长回退到片头附近(self, client, clip):
        asset_id = _upload_source(client, clip).json()["asset_id"]

        response = client.get(_url(asset_id, "/thumb"), params={"t_sec": 99})

        assert response.status_code == 200

    def test_比一秒还短的素材也能出缩略图(self, client, clip_factory):
        """0.4 秒的素材：默认 t_sec=1 落在片尾之后，也要退回片头附近抽到帧。
        以前直接拿 0.5s 去 seek，抽不出帧 → 422 → 时间轴/素材卡黑块。"""
        data = clip_factory("短素材.mp4", "00FF00", 12).read_bytes()
        asset_id = _upload_source(client, data, "短素材.mp4").json()["asset_id"]

        response = client.get(_url(asset_id, "/thumb"), params={"width": 160})

        assert response.status_code == 200
        assert response.content[:2] == b"\xff\xd8"

    def test_宽度限在_80_到_640(self, client, clip):
        asset_id = _upload_source(client, clip).json()["asset_id"]

        assert client.get(_url(asset_id, "/thumb"),
                          params={"width": 60}).status_code == 422
        assert client.get(_url(asset_id, "/thumb"),
                          params={"width": 700}).status_code == 422

    def test_坏文件给_422_人话(self, client, app):
        broken = app.state.config.library_dir / "上传" / "坏.mp4"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_bytes(b"junk")

        response = client.get(_url("上传/坏", "/thumb"))

        assert response.status_code == 422
        assert "坏" in response.json()["detail"]

    def test_同名换内容后缩略图重新抽_并且不让浏览器硬缓存(self, client, app,
                                                            clip, clip_factory):
        """素材移走后同路径再传一条同名的：缩略图必须跟着变，URL 由前端加内容版本。"""
        target = app.state.config.library_dir / "proj" / "cat" / "3.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(clip)
        url = "/api/media/proj/cat/3/thumb"
        first = client.get(url, params={"width": 160})

        target.write_bytes(clip_factory("换了内容.mp4", "00FF00", 30).read_bytes())
        second = client.get(url, params={"width": 160})

        assert first.status_code == 200
        assert second.status_code == 200
        assert first.content != second.content
        assert "no-cache" not in first.headers["cache-control"]  # 走 must-revalidate
        assert "must-revalidate" in first.headers["cache-control"]

    def test_按素材批量取内容版本(self, client, app, clip, clip_factory):
        """前端给缩略图 URL 加 ?v= 用；没传 or 不存在的 id 不报错。"""
        library = app.state.config.library_dir / "proj" / "cat"
        library.mkdir(parents=True, exist_ok=True)
        (library / "3.mp4").write_bytes(clip)
        (library / "4.mp4").write_bytes(
            clip_factory("另一条.mp4", "00FF00", 30).read_bytes())

        response = client.get("/api/media/versions", params=[
            ("asset_ids", "proj/cat/3"),
            ("asset_ids", "proj/cat/4"),
            ("asset_ids", "不存在/1"),
        ])

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"proj/cat/3", "proj/cat/4"}
        assert body["proj/cat/3"] != body["proj/cat/4"]
        assert all(len(value) == 64 for value in body.values())
