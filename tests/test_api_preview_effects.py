"""预览接口的整行特效：这些行不写 ASS，改返回帧地址；烘焙不可用时退回 ASS。"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fractions import Fraction

from server.api import create_app
from server.domain.render.effect_models import RowEffectSpec
from server.domain.subtitle import SubtitleStyle
from server.infra.config import AppConfig
from server.infra.render.effect_bake import BakedRowEffect

REPO_ROOT = Path(__file__).resolve().parents[1]
ANIMATIONS = REPO_ROOT / "config" / "text_animations.json"
EFFECTS = REPO_ROOT / "config" / "text_effects.json"


class FakePreview:
    """预览队列替身：done / failed / new 三种状态，不真起线程。"""

    def __init__(self, baker) -> None:
        self.baker = baker
        self.requested = False

    def status(self, spec, fps) -> str:
        if self.baker.broken:
            raise ValueError("不认识的整行特效「gold」")
        if self.baker.pending:
            return "new"
        return "done" if self.baker.bake_ok else "failed"

    def cached(self, spec, fps):
        return self.baker.bake(spec, fps) if self.baker.bake_ok else None

    def request(self, spec, fps) -> None:
        self.requested = True


class FakeBrokenBaker:
    """模拟参数表里没有这个特效：预览队列直接抛 ValueError。"""

    broken = True
    pending = False
    bake_ok = False

    def __init__(self) -> None:
        self.preview = FakePreview(self)

    def available(self) -> bool:
        return True

    def bake(self, spec, fps):
        raise AssertionError("不该走到烘焙")


class FakeBaker:
    """只回一个结构，不真渲染：预览接口只用它的字段拼 URL。"""

    broken = False

    def __init__(self, available=True, bake_ok=True, pending=False) -> None:
        self._available = available
        self.bake_ok = bake_ok
        self.pending = pending
        self.specs = []
        self.preview = FakePreview(self)

    def available(self) -> bool:
        return self._available

    def missing_assets(self, spec):
        return []

    def bake(self, spec, fps):
        self.specs.append(spec)
        if not self.bake_ok:
            return None
        return BakedRowEffect(
            key="a1b2c3d4e5f60718", frames_dir=Path("frames"),
            frame_count=spec.anim_frames + 1,
            still_path=Path("still.png"), video_path=Path("seq.mov"),
            left=0, top=0, width=spec.canvas_w, height=spec.canvas_h)


def make_client(tmp_path) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output",
                       text_animations_file=ANIMATIONS,
                       text_effects_file=EFFECTS,
                       texture_root=tmp_path / "textures")
    return TestClient(create_app(config))


def payload(preset="gold_in", frames=15) -> dict:
    return {"subtitles": {"enabled": True,
                          "lines": [{"id": "s1", "start_frame": 0,
                                     "end_frame": 90, "text": "默认文本",
                                     "animation": {"preset": preset,
                                                   "frames": frames}}]},
            "canvas": {"w": 1080, "h": 1920}, "fps": "30"}


def dialogue(ass: str) -> list[str]:
    return [row for row in ass.splitlines() if row.startswith("Dialogue:")]


class TestPreviewEffect:
    def test_特效行返回帧地址_且不写_ASS(self, tmp_path):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker()

        data = client.post("/api/subtitles/preview.ass", json=payload()).json()

        assert len(data["effects"]) == 1
        item = data["effects"][0]
        assert item["effect"] == "gold"
        assert item["text"] == "默认文本"
        assert item["anim"]["frame_url"].endswith("/{index}.png")
        assert item["anim"]["still_url"].endswith("/still.png")
        assert item["anim"]["frame_count"] == 16
        assert "默认文本" not in data["ass"]
        assert dialogue(data["ass"]) == []

    def test_烘焙器不可用时退回_ASS(self, tmp_path):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker(available=False)

        data = client.post("/api/subtitles/preview.ass", json=payload()).json()

        assert data["effects"] == []
        assert dialogue(data["ass"])

    def test_烘焙失败时退回_ASS_并提醒(self, tmp_path):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker(bake_ok=False)

        data = client.post("/api/subtitles/preview.ass", json=payload()).json()

        assert data["effects"] == []
        assert any("没烘出来" in message for message in data["warnings"])
        # 烘焙失败的行必须还留在 ASS 里 —— 否则预览里整行字会凭空消失
        assert set("默认文本") <= set("".join(dialogue(data["ass"])))

    def test_后台还在烘时先留在_ASS_并告诉前端轮询(self, tmp_path):
        client = make_client(tmp_path)
        baker = FakeBaker(pending=True)
        client.app.state.effect_baker = baker

        data = client.post("/api/subtitles/preview.ass", json=payload()).json()

        assert data["effects"] == []
        assert data["effects_pending"] is True
        assert baker.preview.requested is True
        assert set("默认文本") <= set("".join(dialogue(data["ass"])))

    def test_参数表漂移时预览不_500_字还在(self, tmp_path):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBrokenBaker()

        response = client.post("/api/subtitles/preview.ass", json=payload())

        assert response.status_code == 200
        data = response.json()
        assert data["effects"] == []
        assert set("默认文本") <= set("".join(dialogue(data["ass"])))

    def test_动画帧按工程画布坐标铺满(self, tmp_path):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker()

        data = client.post("/api/subtitles/preview.ass", json=payload()).json()

        anim = data["effects"][0]["anim"]
        # 帧图是缩过的，但画的位置必须是工程画布那么大，否则预览里会缩成小图
        assert anim["frame_w"] == 1080 and anim["frame_h"] == 1920
        assert anim["frame_x"] == 0 and anim["frame_y"] == 0

    def test_普通动画不受影响(self, tmp_path):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker()

        data = client.post("/api/subtitles/preview.ass",
                           json=payload("fade_in")).json()

        assert data["effects"] == []
        assert dialogue(data["ass"])


class TestEffectFrameRoutes:
    def test_不认识的_key_给_404(self, tmp_path):
        client = make_client(tmp_path)

        response = client.get("/api/subtitles/effect/frames/not-a-key/0.png")

        assert response.status_code == 404

    def test_还没烘焙的帧给_404(self, tmp_path):
        client = make_client(tmp_path)

        response = client.get(
            "/api/subtitles/effect/frames/a1b2c3d4e5f60718/0.png")

        assert response.status_code == 404
        assert "没" in response.json()["detail"]


class TestPreviewQuality:
    def test_三档烘焙画布尺寸(self, tmp_path):
        expected = {540: (304, 540), 720: (406, 720), 1080: (1080, 1920)}
        for quality, size in expected.items():
            client = make_client(tmp_path)
            baker = FakeBaker()
            client.app.state.effect_baker = baker

            data = client.post(f"/api/subtitles/preview.ass?quality={quality}",
                               json=payload()).json()

            assert data["effects"], f"{quality} 档应该返回烘焙帧"
            assert (baker.specs[0].canvas_w, baker.specs[0].canvas_h) == size

    def test_非法画质给_422(self, tmp_path):
        client = make_client(tmp_path)
        client.app.state.effect_baker = FakeBaker()

        response = client.post("/api/subtitles/preview.ass?quality=360",
                               json=payload())

        assert response.status_code == 422
        assert "540/720/1080" in response.json()["detail"]


def preview_body(fps: str = "25", start: int = 0, end: int = 90,
                 frames: int = 15) -> dict:
    return {"subtitles": {"enabled": True,
                          "lines": [{"id": "s1", "start_frame": start,
                                     "end_frame": end, "text": "默认文本",
                                     "animation": {"preset": "gold_in",
                                                   "frames": frames}}]},
            "canvas": {"w": 1080, "h": 1920}, "fps": fps}


class TestPreviewProjectFps:
    def test_25fps工程预览按25fps烘焙_时间按工程fps(self, tmp_path):
        client = make_client(tmp_path)
        baker = FakeBaker()
        client.app.state.effect_baker = baker

        data = client.post("/api/subtitles/preview.ass",
                           json=preview_body("25", 469, 500, 15)).json()

        item = data["effects"][0]
        anim = item["anim"]
        assert anim["fps"] == 25.0          # 预览跟工程 fps，不再固定 30
        assert item["start_sec"] == 469 / 25
        assert item["end_sec"] == 500 / 25
        assert anim["start_sec"] == 469 / 25
        assert abs((anim["end_sec"] - anim["start_sec"]) - 15 / 25) < 1e-9
        # 烘焙直接按工程帧号，不做 30fps 换算
        assert baker.specs[0].anim_frames == 15
        assert baker.specs[0].start_frame == 469
        assert anim["frame_count"] == 16

    def test_30fps工程不改变spec_不重烘(self, tmp_path):
        client = make_client(tmp_path)
        baker = FakeBaker()
        client.app.state.effect_baker = baker

        data = client.post("/api/subtitles/preview.ass",
                           json=preview_body("30", 0, 90, 15)).json()

        spec = baker.specs[0]
        assert (spec.start_frame, spec.end_frame, spec.anim_frames) == (0, 90, 15)
        assert data["effects"][0]["anim"]["fps"] == 30.0


def test_工程fps的缓存key稳定(tmp_path):
    """同一行、同一工程帧率 → key 逐字节一致，不会反复重烘。"""
    client = make_client(tmp_path)
    baker = client.app.state.effect_baker
    preset = baker.catalog.get("gold")
    spec = RowEffectSpec(
        id="fx", effect_id="gold", text="默认文本", start_frame=0,
        end_frame=90, anim_frames=15, canvas_w=1080, canvas_h=1920,
        style=SubtitleStyle(size=40.0, x=540, y=960),
        x=540, y=960, ink_height=40.0)

    assert baker.key_of(spec, preset, Fraction(30)) == baker.key_of(
        spec, preset, Fraction(30))
