"""预览接口的 GL 材质扩展：gl=0 行为不变、pending 回退、就绪字段、路由 404。

硬件/ffmpeg 都不真跑：材料队列用替身，只锁协议和回退规则。
真正的渲染对比在 `scripts/bench/gl_preview_api_check.mjs` 里做。
"""

import time
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from server.api import create_app
from server.infra.config import AppConfig
from server.infra.render import effect_gl_material
from server.infra.render.effect_bake import BakedRowEffect

REPO_ROOT = Path(__file__).resolve().parents[1]
ANIMATIONS = REPO_ROOT / "config" / "text_animations.json"
EFFECTS = REPO_ROOT / "config" / "text_effects.json"
KEY = "a1b2c3d4e5f60718"


class FakePreview:
    """预览队列替身：不真起线程。"""

    def __init__(self, baker) -> None:
        self.baker = baker

    def status(self, spec, fps) -> str:
        return "done" if self.baker.bake_ok else "failed"

    def cached(self, spec, fps):
        return self.baker.bake(spec, fps) if self.baker.bake_ok else None

    def request(self, spec, fps) -> None:
        self.baker.requested = True


class FakeBaker:
    """只回结构，不真渲染。"""

    def __init__(self, bake_ok=True) -> None:
        self.bake_ok = bake_ok
        self.requested = False
        self.preview = FakePreview(self)

    def available(self) -> bool:
        return True

    def missing_assets(self, spec):
        return []

    def bake(self, spec, fps):
        if not self.bake_ok:
            return None
        return BakedRowEffect(
            key=KEY, frames_dir=Path("frames"), frame_count=16,
            still_path=Path("still.png"), video_path=Path("seq.mov"),
            left=0, top=0, width=spec.canvas_w, height=spec.canvas_h)


def make_client(tmp_path) -> TestClient:
    # effect_cache_dir 是派生属性：workspace_dir = library_dir.parent，即 tmp_path
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output",
                       text_animations_file=ANIMATIONS,
                       text_effects_file=EFFECTS,
                       texture_root=tmp_path / "textures")
    return TestClient(create_app(config))


def snow_payload() -> dict:
    return {"subtitles": {"enabled": True,
                          "lines": [{"id": "s1", "start_frame": 0,
                                     "end_frame": 90, "text": "冰雪测试",
                                     "animation": {"preset": "snow_in",
                                                   "frames": 15}}]},
            "canvas": {"w": 1080, "h": 1920}, "fps": "30"}


GL_ITEM = {"key": KEY, "canvas": [202, 360], "roi": [0, 0, 202, 360],
           "frame_count": 16,
           "frame_url": f"/api/subtitles/effect/gl/{KEY}/{{index}}.png",
           "scalars_url": f"/api/subtitles/effect/gl/{KEY}/scalars.json",
           "particle_url": f"/api/subtitles/effect/gl/{KEY}/particle/{{index}}.png"}


def attach_as(monkeypatch, item, pending: bool = False) -> None:
    monkeypatch.setattr(effect_gl_material, "attach",
                        lambda baker, spec, fps: (item, pending))


class TestPreviewGlFlag:
    def test_不带_gl_参数时结构不变_只多两个常量字段(self, tmp_path, monkeypatch):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker()
        attach_as(monkeypatch, GL_ITEM, pending=False)   # 就算材料就绪也不该被用上

        data = client.post("/api/subtitles/preview.ass", json=snow_payload()).json()

        assert list(data.keys()) == ["ass", "warnings", "textures", "huazi",
                                     "huazi_pending", "effects", "effects_pending",
                                     "gl_pending"]
        assert data["gl_pending"] is False
        assert data["textures"] == [] and data["huazi"] == []
        assert data["effects_pending"] is False
        item = data["effects"][0]
        assert list(item.keys()) == ["effect", "text", "start_sec", "end_sec", "w",
                                     "h", "image_url", "anim", "gl"]
        assert item["effect"] == "snow"
        assert item["text"] == "冰雪测试"
        assert item["start_sec"] == 0.0 and item["end_sec"] == 3.0
        assert (item["w"], item["h"]) == (1080, 1920)
        assert item["image_url"] == f"/api/subtitles/effect/frames/{KEY}/still.png"
        assert item["gl"] is None
        anim = item["anim"]
        assert anim["frame_count"] == 16 and anim["fps"] == 30.0
        assert anim["frame_url"].endswith("/{index}.png")
        assert anim["frame_x"] == 0 and anim["frame_w"] == 1080
        assert "冰雪测试" not in data["ass"]

    def test_gl_材料没就绪时只置_pending_不挂_gl(self, tmp_path, monkeypatch):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker()
        attach_as(monkeypatch, None, pending=True)

        data = client.post("/api/subtitles/preview.ass?gl=1",
                           json=snow_payload()).json()

        assert data["gl_pending"] is True
        assert data["effects"][0]["gl"] is None

    def test_gl_材料就绪时挂完整_gl_块_且_2D_字段不变(self, tmp_path, monkeypatch):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker()
        attach_as(monkeypatch, GL_ITEM, pending=False)

        data = client.post("/api/subtitles/preview.ass?gl=1",
                           json=snow_payload()).json()

        assert data["gl_pending"] is False
        item = data["effects"][0]
        assert item["gl"] == GL_ITEM
        assert item["anim"]["frame_count"] == 16
        assert item["image_url"].endswith("/still.png")

    def test_gl_材料失败时不挂_gl_也不反复_pending(self, tmp_path, monkeypatch):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker()
        attach_as(monkeypatch, None, pending=False)

        data = client.post("/api/subtitles/preview.ass?gl=1",
                           json=snow_payload()).json()

        assert data["gl_pending"] is False
        assert data["effects"][0]["gl"] is None

    def test_gold_行不接_gl(self, tmp_path, monkeypatch):
        queue = queue_of(tmp_path)
        called = []
        monkeypatch.setattr(effect_gl_material, "queue_of", lambda baker: queue)
        monkeypatch.setattr(queue, "state",
                            lambda spec, fps: called.append(spec) or "done")

        item, pending = effect_gl_material.attach(
            object(), SimpleNamespace(effect_id="gold"), "30")

        assert (item, pending) == (None, False)
        assert called == []


class TestGlMaterialRoutes:
    def test_key_非法给_404(self, tmp_path):
        client = make_client(tmp_path)
        response = client.get("/api/subtitles/effect/gl/not-a-key/text_0000.png")
        particle = client.get("/api/subtitles/effect/gl/not-a-key/particle/0.png")
        assert response.status_code == 404
        assert particle.status_code == 404

    def test_缓存缺失给_404(self, tmp_path):
        client = make_client(tmp_path)
        response = client.get(f"/api/subtitles/effect/gl/{KEY}/scalars.json")
        assert response.status_code == 404

    def test_材料就绪时能取到_png_和_json(self, tmp_path):
        client = make_client(tmp_path)
        folder = tmp_path / "cache" / "effect" / KEY / "gl"
        folder.mkdir(parents=True)
        (folder / "text_0000.png").write_bytes(b"fake-png")
        (folder / "scalars.json").write_text("[]", encoding="utf-8")

        (folder / "particle_0000.png").write_bytes(b"fake-particle")

        png = client.get(f"/api/subtitles/effect/gl/{KEY}/0.png")
        particle = client.get(f"/api/subtitles/effect/gl/{KEY}/particle/0.png")
        scalars = client.get(f"/api/subtitles/effect/gl/{KEY}/scalars.json")

        assert png.status_code == 200 and png.content == b"fake-png"
        assert png.headers["content-type"] == "image/png"
        assert particle.status_code == 200 and particle.content == b"fake-particle"
        assert scalars.status_code == 200 and scalars.json() == []

    def test_粒子图_缺帧给_404_帧号非数字给_404(self, tmp_path):
        client = make_client(tmp_path)
        bad_index = client.get(f"/api/subtitles/effect/gl/{KEY}/particle/x.png")
        missing = client.get(f"/api/subtitles/effect/gl/{KEY}/particle/3.png")

        assert bad_index.status_code == 404
        assert missing.status_code == 404


class QueueBaker:
    """队列状态机的替身：key_of 固定、不真起子进程。"""

    def __init__(self, root: Path) -> None:
        self.cache_dir = root
        self.catalog = SimpleNamespace(get=lambda effect_id: object())
        self.preview = SimpleNamespace(
            _payload=lambda spec, fps: {"id": "gl_s1", "effect_id": "snow"})

    def key_of(self, spec, preset, fps) -> str:
        return KEY


def queue_of(tmp_path) -> effect_gl_material.GlMaterialQueue:
    return effect_gl_material.GlMaterialQueue(QueueBaker(tmp_path))


def fake_spec():
    return SimpleNamespace(effect_id="snow", preview_progress=None, anim_frames=15)


class TestGlMaterialQueue:
    def test_manifest_在就是_done_且_item_字段齐(self, tmp_path):
        folder = tmp_path / KEY / "gl"
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(
            '{"revision": "' + effect_gl_material.MATERIAL_REVISION + '", '
            '"canvas": [202, 360], "roi": [0, 0, 202, 360], "frame_count": 16, '
            '"particles": true}', encoding="utf-8")
        queue = queue_of(tmp_path)
        spec, fps = fake_spec(), "30"

        assert queue.state(spec, fps) == "done"
        assert queue.item(spec, fps) == GL_ITEM

    def test_manifest_没粒子标记时不给_particle_url(self, tmp_path):
        """旧材料（没粒子层）不能挂粒子地址；前端拿不到会回退 2D，不会少一层还照画。"""
        folder = tmp_path / KEY / "gl"
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(
            '{"revision": "' + effect_gl_material.MATERIAL_REVISION + '", '
            '"canvas": [202, 360], "roi": [0, 0, 202, 360], "frame_count": 16}',
            encoding="utf-8")
        queue = queue_of(tmp_path)

        item = queue.item(fake_spec(), "30")

        assert item is not None and "particle_url" not in item

    def test_旧版本_manifest_不算就绪(self, tmp_path, monkeypatch):
        folder = tmp_path / KEY / "gl"
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(
            '{"revision": "old", "canvas": [202, 360], "roi": [0, 0, 202, 360], '
            '"frame_count": 16}', encoding="utf-8")
        queue = queue_of(tmp_path)
        spawned = []
        monkeypatch.setattr(queue, "_spawn", lambda key, path: spawned.append(key))

        assert queue.item(fake_spec(), "30") is None
        queue.request(fake_spec(), "30")
        assert spawned == [KEY]

    def test_超时判失败_并清半成品目录(self, tmp_path):
        (tmp_path / KEY / "gl").mkdir(parents=True)
        (tmp_path / KEY / "gl" / "text_0000.png").write_bytes(b"half")
        queue = queue_of(tmp_path)
        queue._entries[KEY] = {"status": "running", "started": time.monotonic() - 61}
        spec, fps = fake_spec(), "30"

        assert queue.state(spec, fps) == "failed"
        assert not (tmp_path / KEY / "gl").exists()

    def test_failed_之后不再起子进程(self, tmp_path, monkeypatch):
        queue = queue_of(tmp_path)
        spawned = []
        monkeypatch.setattr(queue, "_spawn", lambda key, path: spawned.append(key))
        queue._entries[KEY] = {"status": "failed"}
        spec, fps = fake_spec(), "30"

        queue.request(spec, fps)

        assert spawned == []
        assert queue.state(spec, fps) == "failed"

    def test_同一时间只跑一个子进程(self, tmp_path, monkeypatch):
        queue = queue_of(tmp_path)
        spawned = []
        monkeypatch.setattr(queue, "_spawn", lambda key, path: spawned.append(key))
        queue._entries[KEY] = {"status": "running", "started": time.monotonic(),
                               "proc": SimpleNamespace(poll=lambda: None)}
        spec, fps = fake_spec(), "30"

        queue.request(spec, fps)

        assert spawned == []


class MultiKeyBaker(QueueBaker):
    """key 跟着 spec 走：用来模拟「改文字 → 新 key、旧 key 不再被轮询」。"""

    def key_of(self, spec, preset, fps) -> str:
        return spec.key


def keyed_spec(key: str):
    return SimpleNamespace(effect_id="snow", preview_progress=None, anim_frames=15,
                           key=key)


class TestStaleRunningKey:
    """旧 key 子进程跑完后如果没人再轮询它，entry 会一直 running 卡住单飞锁。"""

    OLD_KEY = "0" * 16
    NEW_KEY = "f" * 16

    def make_queue(self, tmp_path) -> effect_gl_material.GlMaterialQueue:
        return effect_gl_material.GlMaterialQueue(MultiKeyBaker(tmp_path))

    def test_旧_key_跑完没人轮询_新_key_照样能起(self, tmp_path, monkeypatch):
        queue = self.make_queue(tmp_path)
        exited = SimpleNamespace(poll=lambda: 0)   # 子进程已退出，但 manifest 没写成
        queue._entries[self.OLD_KEY] = {"status": "running",
                                        "started": time.monotonic(), "proc": exited}
        spawned = []
        monkeypatch.setattr(queue, "_spawn", lambda key, path: spawned.append(key))

        queue.request(keyed_spec(self.NEW_KEY), "30")

        assert spawned == [self.NEW_KEY], "旧 key 不该把新 key 的单飞锁占死"
        assert queue._entries[self.OLD_KEY]["status"] == "failed"
        assert not (tmp_path / self.OLD_KEY / "gl").exists()

    def test_旧_key_材料其实已就绪_收尾成_done_且不重跑(self, tmp_path, monkeypatch):
        queue = self.make_queue(tmp_path)
        folder = tmp_path / self.OLD_KEY / "gl"
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(
            '{"revision": "' + effect_gl_material.MATERIAL_REVISION + '", '
            '"canvas": [202, 360], "roi": [0, 0, 202, 360], "frame_count": 16}',
            encoding="utf-8")
        exited = SimpleNamespace(poll=lambda: 0)
        queue._entries[self.OLD_KEY] = {"status": "running",
                                        "started": time.monotonic(), "proc": exited}
        spawned = []
        monkeypatch.setattr(queue, "_spawn", lambda key, path: spawned.append(key))

        queue.request(keyed_spec(self.NEW_KEY), "30")

        assert spawned == [self.NEW_KEY]
        assert queue._entries[self.OLD_KEY]["status"] == "done"
        assert queue.state(keyed_spec(self.OLD_KEY), "30") == "done"


def test_gl材质用工程帧率出spec(tmp_path, monkeypatch):
    client = make_client(tmp_path)
    client.app.state.effect_baker = FakeBaker()
    calls = []
    monkeypatch.setattr(effect_gl_material, "attach",
                        lambda baker, spec, fps:
                        calls.append((spec, fps)) or (GL_ITEM, False))
    body = snow_payload()
    body["fps"] = "25"
    body["subtitles"]["lines"][0]["animation"]["frames"] = 15

    data = client.post("/api/subtitles/preview.ass?gl=1", json=body).json()

    assert data["effects"][0]["anim"]["fps"] == 25.0
    assert calls and calls[0][1] == Fraction(25, 1)
    assert calls[0][0].anim_frames == 15
