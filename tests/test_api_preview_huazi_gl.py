"""动画花字预览的 GL 扩展：gl=0 行为不变、pending/就绪/失败、静态不挂 gl、路由、队列。

硬件/ffmpeg 不真跑：烘焙结果和 GL 材料队列都用替身，只锁协议和回退规则。
真正的渲染对比在 `scripts/bench/gl_preview_huazi_check.mjs` 里做；这里另有一条
「worker 算的 region 与真实烘焙 region.json 一致」的对拍，防止私有几何方法漂了没人发现。
"""

import json
import time
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.api import create_app, preview_subtitles
from server.domain.render.overlay_models import HuaziOverlaySpec
from server.infra.config import AppConfig
from server.infra.render import huazi_gl_material, huazi_gl_worker
from server.infra.render.huazi_bake import HuaziBaker

REPO_ROOT = Path(__file__).resolve().parents[1]
ANIMATIONS = REPO_ROOT / "config" / "text_animations.json"
HUAZI_STYLES = REPO_ROOT / "config" / "huazi_styles.json"
KEY = "a1b2c3d4e5f60718"
GL_ITEM = {"key": KEY, "canvas": [453, 188], "left": 322, "top": 1257,
           "frame_count": 14,
           "motions_url": f"/api/subtitles/huazi/gl/{KEY}/motions.json"}


@pytest.fixture()
def client(tmp_path) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output",
                       text_animations_file=ANIMATIONS,
                       huazi_styles_file=HUAZI_STYLES,
                       texture_root=tmp_path / "textures")
    return TestClient(create_app(config))


def payload(animation: dict | None) -> dict:
    line = {"id": "h1", "start_frame": 0, "end_frame": 90, "text": "花字测试",
            "huazi": {"style": "yellow"}}
    if animation is not None:
        line["animation"] = animation
    return {"subtitles": {"enabled": True, "style": {"font": "特黑体", "size_pct": 4.375},
                          "lines": [line]},
            "canvas": {"w": 1080, "h": 1920}, "fps": "30"}


FAKE_BAKED = SimpleNamespace(key=KEY, frame_count=15, left=322, top=1257,
                             width=453, height=188)


def fake_bake_ready(monkeypatch) -> None:
    """把动画烘焙和静态花字 PNG 都短路掉：只测接口协议。"""
    monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "cached",
                        lambda baker, spec, preset: FAKE_BAKED)
    monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "request",
                        lambda *args: None)
    monkeypatch.setattr(preview_subtitles.huazi_preview_queue, "is_cached",
                        lambda *args: False)


def attach_as(monkeypatch, item, pending: bool) -> list:
    calls = []
    monkeypatch.setattr(huazi_gl_material, "attach",
                        lambda *args: calls.append(args) or (item, pending))
    return calls


class TestPreviewHuaziGl:
    def test_不带_gl_参数时结构不变_只多两个常量字段(self, client, monkeypatch):
        fake_bake_ready(monkeypatch)
        calls = attach_as(monkeypatch, GL_ITEM, pending=False)   # 就算就绪也不该被用上

        data = client.post("/api/subtitles/preview.ass",
                           json=payload({"preset": "fade_in", "frames": 15})).json()

        assert list(data.keys()) == ["ass", "warnings", "textures", "huazi",
                                     "huazi_pending", "effects", "effects_pending",
                                     "gl_pending"]
        assert data["gl_pending"] is False
        assert data["huazi_pending"] is False
        assert calls == []
        item = data["huazi"][0]
        assert list(item.keys()) == ["style", "text", "start_sec", "end_sec", "w",
                                     "h", "image_url", "anim", "gl"]
        assert item["style"] == "yellow" and item["text"] == "花字测试"
        assert item["start_sec"] == 0.0 and item["end_sec"] == 3.0
        assert item["gl"] is None
        anim = item["anim"]
        assert anim["frame_count"] == 15 and anim["fps"] == 30.0
        assert anim["frame_url"].endswith("/{index}.png")
        assert anim["frame_x"] == 322 and anim["frame_w"] == 453
        assert "花字测试" not in data["ass"]

    def test_gl_材料没就绪时只置_pending_不挂_gl(self, client, monkeypatch):
        fake_bake_ready(monkeypatch)
        attach_as(monkeypatch, None, pending=True)

        data = client.post("/api/subtitles/preview.ass?gl=1",
                           json=payload({"preset": "fade_in", "frames": 15})).json()

        assert data["gl_pending"] is True
        assert data["huazi"][0]["gl"] is None

    def test_gl_材料就绪时挂完整_gl_块_且_2D_字段不变(self, client, monkeypatch):
        fake_bake_ready(monkeypatch)
        attach_as(monkeypatch, GL_ITEM, pending=False)

        data = client.post("/api/subtitles/preview.ass?gl=1",
                           json=payload({"preset": "fade_in", "frames": 15})).json()

        item = data["huazi"][0]
        assert data["gl_pending"] is False
        assert item["gl"] == GL_ITEM
        assert item["anim"]["frame_count"] == 15
        assert item["image_url"].endswith("/still.png")

    def test_gl_材料失败时不挂_gl_也不反复_pending(self, client, monkeypatch):
        fake_bake_ready(monkeypatch)
        attach_as(monkeypatch, None, pending=False)

        data = client.post("/api/subtitles/preview.ass?gl=1",
                           json=payload({"preset": "fade_in", "frames": 15})).json()

        assert data["gl_pending"] is False
        assert data["huazi"][0]["gl"] is None


class TestHuaziPreviewProjectFps:
    def test_25fps工程花字预览也按25fps烘焙(self, client, monkeypatch):
        seen = []
        monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "cached",
                            lambda baker, spec, preset:
                            seen.append(spec) or FAKE_BAKED)
        monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "request",
                            lambda *args: None)
        monkeypatch.setattr(preview_subtitles.huazi_preview_queue, "is_cached",
                            lambda *args: False)
        calls = attach_as(monkeypatch, GL_ITEM, pending=False)

        body = payload({"preset": "fade_in", "frames": 15})
        body["fps"] = "25"
        data = client.post("/api/subtitles/preview.ass?gl=1", json=body).json()

        item = data["huazi"][0]
        assert item["anim"]["fps"] == 25.0        # 预览跟工程 fps，不再固定 30
        assert item["start_sec"] == 0.0 and item["end_sec"] == 90 / 25
        assert abs((item["anim"]["end_sec"] - item["anim"]["start_sec"]) - 15 / 25) < 1e-9
        # 烘焙直接用工程帧号（不换到 30fps）；GL 材料也拿同一份 spec + F(25,1)
        assert seen and seen[0].animation_frames == 15
        assert seen[0].end_frame == 90
        assert calls and calls[0][-1] == Fraction(25, 1)
        assert calls[0][3].animation_frames == 15


class TestStaticHuaziUnaffected:
    def test_静态花字不挂_gl_也不登记材料(self, client, monkeypatch):
        calls = attach_as(monkeypatch, GL_ITEM, pending=False)
        deadline = time.monotonic() + 30.0
        data = {}
        while time.monotonic() < deadline:
            data = client.post("/api/subtitles/preview.ass?gl=1",
                               json=payload(None)).json()
            if data.get("huazi"):
                break
            assert data.get("huazi_pending") is True, "既没图也没 pending，兜底坏了"
            time.sleep(0.2)
        item = data["huazi"][0]
        assert item["gl"] is None and item.get("anim") is None
        # 静态花字是整行 PNG，不走动画 fps；URL/缓存 key 与预览帧率无关
        assert item["image_url"].startswith("/api/subtitles/huazi/")
        assert item["image_url"].endswith(".png")
        assert data["gl_pending"] is False
        assert calls == []


class TestHuaziGlRoutes:
    def test_motions_key_非法给_404(self, client):
        response = client.get("/api/subtitles/huazi/gl/not-a-key/motions.json")
        assert response.status_code == 404

    def test_motions_没生成给_404(self, client):
        response = client.get(f"/api/subtitles/huazi/gl/{KEY}/motions.json")
        assert response.status_code == 404

    def test_字图能取到_文件名非法给_404(self, client):
        folder = client.app.state.huazi_factory.cache_dir / "chars"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "0123456789abcdef-l0.png").write_bytes(b"fake-png")

        ok = client.get("/api/subtitles/huazi/char/0123456789abcdef-l0.png")
        bad = client.get("/api/subtitles/huazi/char/../../etc.png")

        assert ok.status_code == 200 and ok.content == b"fake-png"
        assert bad.status_code == 404


class QueueFactory:
    """队列只用到 cache_dir；payload 里那几个路径属性给个空值即可。"""

    def __init__(self, root: Path) -> None:
        self.cache_dir = root
        self.fonts_root = None
        self.texture_root = None
        self.ffmpeg = None


def queue_of(tmp_path) -> huazi_gl_material.HuaziGlMaterialQueue:
    return huazi_gl_material.HuaziGlMaterialQueue(QueueFactory(tmp_path))


def queue_overlay() -> HuaziOverlaySpec:
    return HuaziOverlaySpec(
        id="q", style_id="yellow", text="花", start_frame=0, end_frame=90,
        ink_height=40.0, x=540, y=1344, canvas_w=1080, canvas_h=1920)


def write_manifest(root: Path, key: str, revision: str) -> None:
    folder = root / "gl" / key
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(
        json.dumps({"revision": revision, "key": key, "canvas": [453, 188],
                    "left": 322, "top": 1257, "frame_count": 14}),
        encoding="utf-8")


class TestHuaziGlQueue:
    def test_manifest_就绪且版本对才算_done(self, tmp_path):
        write_manifest(tmp_path, KEY, huazi_gl_material.MATERIAL_REVISION)
        queue = queue_of(tmp_path)

        assert queue.status(KEY) == "done"
        assert queue.item(KEY) == GL_ITEM

    def test_旧版本_manifest_不算就绪_并会重生成(self, tmp_path, monkeypatch):
        write_manifest(tmp_path, KEY, "old")
        queue = queue_of(tmp_path)
        spawned = []
        monkeypatch.setattr(queue, "_spawn", lambda key, path: spawned.append(key))

        assert queue.item(KEY) is None
        queue.request(None, KEY, queue_overlay(), Fraction(30))
        assert spawned == [KEY]

    def test_超时判失败_并清半成品目录(self, tmp_path):
        (tmp_path / "gl" / KEY).mkdir(parents=True)
        (tmp_path / "gl" / KEY / "motions.json").write_text("{}", encoding="utf-8")
        queue = queue_of(tmp_path)
        queue._entries[KEY] = {"status": "running", "started": time.monotonic() - 61}

        assert queue.status(KEY) == "failed"
        assert not (tmp_path / "gl" / KEY).exists()

    def test_failed_之后不再起子进程(self, tmp_path, monkeypatch):
        queue = queue_of(tmp_path)
        spawned = []
        monkeypatch.setattr(queue, "_spawn", lambda key, path: spawned.append(key))
        queue._entries[KEY] = {"status": "failed"}

        queue.request(None, KEY, queue_overlay(), Fraction(30))

        assert spawned == []
        assert queue.status(KEY) == "failed"

    def test_旧_key_跑完后不再卡住单飞锁(self, tmp_path, monkeypatch):
        """换行/改字后旧 key 可能再也不被轮询；它跑完了新的行不能被永久卡住。"""
        old_key = "0" * 16
        write_manifest(tmp_path, old_key, huazi_gl_material.MATERIAL_REVISION)
        queue = queue_of(tmp_path)
        queue._entries[old_key] = {"status": "running", "started": time.monotonic()}
        spawned = []
        monkeypatch.setattr(queue, "_spawn", lambda key, path: spawned.append(key))

        queue.request(None, KEY, queue_overlay(), Fraction(30))

        assert spawned == [KEY]


class TestWorkerGeometryParity:
    def test_worker_region_与真实烘焙_region_一致(self, client):
        """对拍：worker 用私有几何算的 region/帧数必须和 `HuaziBaker` 烘出来的一致。"""
        state = client.app.state
        factory = state.huazi_factory
        if not factory.available():
            pytest.skip("这台机器没有花字栅格能力（缺字体/ffmpeg）")
        chars = state.huazi_chars
        preset = state.animation_catalog.get("fade_in")
        overlay = HuaziOverlaySpec(
            id="h_parity", style_id="yellow", text="花字", start_frame=0,
            end_frame=90, ink_height=40.0, x=540, y=1344, canvas_w=1080,
            canvas_h=1920, font="特黑体", animation_preset="fade_in",
            animation_frames=6)
        baker = HuaziBaker(factory, chars, Fraction(30))
        baked = baker.bake(overlay, preset)
        assert baked is not None
        region = json.loads((baked.frames_dir.parent / "region.json")
                            .read_text(encoding="utf-8"))
        pairs, group, center = huazi_gl_worker._pairs_of(chars, overlay, preset)
        left, top, width, height = huazi_gl_worker._region_of_pairs(
            pairs, overlay.animation_frames, group, center, overlay)
        assert (left, top, width, height) == (region["left"], region["top"],
                                              region["width"], region["height"])
        dims = {path: huazi_gl_worker._dims_of(path)
                for sprite, _, _ in pairs for path in sprite.layers}
        frames = huazi_gl_worker._frames_of(pairs, group, center, overlay, dims,
                                            left, top)
        # GL 只生成前 frames-1 帧：最后一帧/定格图 CPU 用整行栅格裁切，归 2D 层
        assert len(frames) == overlay.animation_frames - 1
        assert len(frames[0]["quads"]) > 0
