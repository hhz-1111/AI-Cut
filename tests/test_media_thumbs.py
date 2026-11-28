"""缩略图服务端：并发只抽一次、临时文件原子替换、540p 代理优先、304 缓存。

背景（性能审计）：一条片子的胶片一次进页会并发打同一批 /thumb；改前同一张图 10 个
并发请求会起 10 个 ffmpeg（HDD 上互相拖），而且 ffmpeg 直写目标文件、并发读可能读到
半张图。这里守住四件事：
1. 同 target 并发 → 只有一次真正抽帧；
2. 写临时文件 + 原子 rename，失败不留半截/临时文件；
3. 540p 代理存在就从代理抽帧，缺了回退原片；
4. 响应带 ETag/Last-Modified，条件请求回 304（二次进页不回图）。
"""

import concurrent.futures
import threading
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.api import routes_media
from server.infra.config import AppConfig
from server.infra.media import LocalLibrary
from server.infra.media import preview_proxy, thumb_cache

SOURCE_NAME = "源片.mp4"

FAKE_JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


@pytest.fixture()
def app(tmp_path):
    return create_app(AppConfig(
        projects_dir=tmp_path / "projects", library_dir=tmp_path / "library",
        output_dir=tmp_path / "output"))


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def library(tmp_path, clip_factory):
    library_dir = tmp_path / "library"
    target = library_dir / "上传" / SOURCE_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(clip_factory(SOURCE_NAME, "FFCC00", 30).read_bytes())
    return library_dir


def _thumb_url(asset_id: str) -> str:
    return "/api/media/" + quote(asset_id) + "/thumb"


def _fake_extract(record: list, write: bool = True):
    def extract(source, temp, seek_sec, width):
        record.append((str(source), round(float(seek_sec), 3), int(width)))
        if write:
            with open(temp, "wb") as out:
                out.write(FAKE_JPEG)
    return extract


def _target(tmp_path) -> "Path":
    folder = tmp_path / "workspace" / "thumbs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "probe.jpg"


# ---------- 1. 同 target 并发只抽一次 ----------

def test_并发同图只抽一次帧(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(thumb_cache, "_extract_frame", _fake_extract(calls))
    source = tmp_path / "source.mp4"
    source.write_bytes(b"fake-video")
    target = _target(tmp_path)
    barrier = threading.Barrier(8)

    def worker() -> None:
        barrier.wait()
        thumb_cache.ensure_thumb(source, target, 5.0, 160)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(worker) for _ in range(8)]
        for future in futures:
            future.result()

    assert len(calls) == 1, "同一张图 8 个并发请求只能真正抽 1 次"
    assert target.read_bytes() == FAKE_JPEG


def test_抽帧失败时并发等待方一起收到错误(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(thumb_cache, "_extract_frame",
                        _fake_extract(calls, write=False))
    source = tmp_path / "source.mp4"
    source.write_bytes(b"fake-video")
    target = _target(tmp_path)
    barrier = threading.Barrier(4)
    results = []

    def worker() -> None:
        barrier.wait()
        try:
            thumb_cache.ensure_thumb(source, target, 5.0, 160)
            results.append("ok")
        except RuntimeError:
            results.append("error")

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        [pool.submit(worker) for _ in range(4)]
    assert results.count("error") == 4
    assert len(calls) == 2, "第一次 seek 失败会退到第 0 帧再试一次，但并发只跑一份"
    assert not target.exists()


# ---------- 2. 原子替换：不写半截目标文件，失败不留垃圾 ----------

def test_临时文件写完才原子替换(tmp_path, monkeypatch):
    observed = {}
    source = tmp_path / "source.mp4"
    source.write_bytes(b"fake-video")
    target = _target(tmp_path)

    def extract(source_path, temp, seek_sec, width):
        observed["target_during"] = target.exists()
        assert target.name not in temp.name, "抽帧必须写临时文件，不能直接写目标"
        with open(temp, "wb") as out:
            out.write(FAKE_JPEG)

    monkeypatch.setattr(thumb_cache, "_extract_frame", extract)
    thumb_cache.ensure_thumb(source, target, 1.0, 160)

    assert observed["target_during"] is False
    assert target.read_bytes() == FAKE_JPEG
    assert list(target.parent.glob("*.tmp*")) == []


def test_抽帧失败不留半截文件(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"fake-video")
    target = _target(tmp_path)

    def boom(source_path, temp, seek_sec, width):
        raise RuntimeError("ffmpeg 炸了")

    monkeypatch.setattr(thumb_cache, "_extract_frame", boom)
    with pytest.raises(RuntimeError):
        thumb_cache.ensure_thumb(source, target, 1.0, 160)

    assert not target.exists()
    assert list(target.parent.glob("*")) == [], "失败不能留下目标或临时文件"


def test_目标已存在就不抽(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"fake-video")
    target = _target(tmp_path)
    target.write_bytes(FAKE_JPEG)

    def should_not_run(*args, **kwargs):
        raise AssertionError("已有缩略图不该再抽")

    monkeypatch.setattr(thumb_cache, "_extract_frame", should_not_run)
    thumb_cache.ensure_thumb(source, target, 1.0, 160)


# ---------- 3. 540p 代理优先 ----------

def test_540p代理在就用它_缺了回退原片(tmp_path):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"fake-video")
    workspace = tmp_path / "workspace"
    proxy = preview_proxy.proxy_path(workspace, source, "h264",
                                     preview_proxy.PROFILE_540P, 1280)

    assert thumb_cache.thumb_source(workspace, source, "h264", 1280) == source
    proxy.parent.mkdir(parents=True, exist_ok=True)
    proxy.write_bytes(b"fake mp4")
    assert thumb_cache.thumb_source(workspace, source, "h264", 1280) == proxy
    proxy.write_bytes(b"")
    assert thumb_cache.thumb_source(workspace, source, "h264", 1280) == source


# ---------- 4. 路由：代理优先 + ETag/304 ----------

def test_路由优先从540p代理抽帧并支持304(client, app, library, monkeypatch):
    asset_id = "上传/源片"
    entry = LocalLibrary.scan(app.state.config.library_dir).entry_of(asset_id)
    info = app.state.media_index.info_of(entry)
    proxy = preview_proxy.proxy_path(
        app.state.config.workspace_dir, entry.path, info["codec"],
        preview_proxy.PROFILE_540P, info["height"])
    proxy.parent.mkdir(parents=True, exist_ok=True)
    proxy.write_bytes(b"fake-540p")

    calls = []

    def fake_ensure(source, target, seek, width):
        calls.append(str(source))
        if not target.is_file():
            target.write_bytes(FAKE_JPEG)

    monkeypatch.setattr(routes_media, "ensure_thumb", fake_ensure)
    first = client.get(_thumb_url(asset_id), params={"width": 160})

    assert first.status_code == 200
    assert calls and calls[0] == str(proxy), "代理存在时要从代理抽帧"
    assert first.content == FAKE_JPEG

    etag = first.headers["etag"]
    last_modified = first.headers["last-modified"]
    assert etag and last_modified
    assert "must-revalidate" in first.headers["cache-control"]

    cached = client.get(_thumb_url(asset_id), params={"width": 160},
                        headers={"If-None-Match": etag})
    assert cached.status_code == 304
    assert cached.content == b""
    assert cached.headers["etag"] == etag

    by_date = client.get(_thumb_url(asset_id), params={"width": 160},
                         headers={"If-Modified-Since": last_modified})
    assert by_date.status_code == 304

    stale = client.get(_thumb_url(asset_id), params={"width": 160},
                       headers={"If-None-Match": '"not-the-etag"'})
    assert stale.status_code == 200


def test_路由代理缺失时回退原片(client, app, library, monkeypatch):
    asset_id = "上传/源片"
    entry = LocalLibrary.scan(app.state.config.library_dir).entry_of(asset_id)
    calls = []

    def fake_ensure(source, target, seek, width):
        calls.append(str(source))
        if not target.is_file():
            target.write_bytes(FAKE_JPEG)

    monkeypatch.setattr(routes_media, "ensure_thumb", fake_ensure)
    response = client.get(_thumb_url(asset_id), params={"width": 160})

    assert response.status_code == 200
    assert calls == [str(entry.path)]
