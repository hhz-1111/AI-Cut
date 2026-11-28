"""字幕预览接口（给前端 JASSUB）：草稿 → ASS 文本，只算不存。

盯四件事：
  1. 和出片同一条代码路：样式、逐行覆盖、入场动画都在
  2. 未保存的草稿也能算（不依赖时间轴里的东西）
  3. 预设名字写错不挂，退成静态并给提醒
  4. 帧率/画布不合法给 422 + 人话
  5. 花字行不进 ASS，改成整画布 PNG 由前端贴（这里顺带验证图片取得到）
"""

from pathlib import Path
import time

import pytest
from fastapi.testclient import TestClient

from server.api import create_app, preview_subtitles
from server.infra.config import AppConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG = REPO_ROOT / "config" / "text_animations.json"
HUAZI_CONFIG = REPO_ROOT / "config" / "huazi_styles.json"


@pytest.fixture()
def client(tmp_path) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output",
                       text_animations_file=CONFIG,
                       huazi_styles_file=HUAZI_CONFIG,
                       texture_root=tmp_path / "textures")
    return TestClient(create_app(config))


@pytest.fixture()
def plain_client(tmp_path) -> TestClient:
    """没配花字样式表的老部署：画面不能因为这次升级变样。"""
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output",
                       text_animations_file=CONFIG,
                       texture_root=tmp_path / "textures")
    return TestClient(create_app(config))


def payload(**subtitles) -> dict:
    data = {
        "enabled": True,
        "style": {"font": "特黑体", "size_pct": 4.375},
        "lines": [{"id": "s1", "start_frame": 0, "end_frame": 90,
                   "text": "预览这一行字幕"}],
    }
    data.update(subtitles)
    return {"subtitles": data, "canvas": {"w": 1080, "h": 1920}, "fps": "30"}


def dialog_lines(ass: str) -> list[str]:
    return [row for row in ass.splitlines() if row.startswith("Dialogue:")]


class TestPreviewAss:
    def test_没有动画就是每行一条(self, client):
        response = client.post("/api/subtitles/preview.ass", json=payload())

        assert response.status_code == 200
        data = response.json()
        assert len(dialog_lines(data["ass"])) == 1
        assert "\\t(" not in data["ass"]

    def test_带动画会展开成多条(self, client):
        response = client.post("/api/subtitles/preview.ass",
                               json=payload(animation={"preset": "fade_in", "frames": 15}))

        data = response.json()
        assert len(dialog_lines(data["ass"])) == 2      # 动画 + 落定保持
        assert "\\t(0,500," in data["ass"]
        assert "\\alpha&HFF&" in data["ass"]

    def test_逐字预设按字拆(self, client):
        body = payload(animation={"preset": "wave_in", "frames": 60})
        body["subtitles"]["lines"][0]["text"] = "测试"
        body["subtitles"]["lines"][0]["end_frame"] = 180

        data = client.post("/api/subtitles/preview.ass", json=body).json()
        events = dialog_lines(data["ass"])

        # 两个字各自连续；每个字多段 \move（按帧采样后拆折线）+ 一条保持
        chars = [event[-1] for event in events]
        assert len(events) >= 6
        assert chars == sorted(chars, key=lambda char: 0 if char == "测" else 1)

    def test_打字机是一个字一个字出现(self, client):
        body = payload(animation={"preset": "typewriter_1"})
        body["subtitles"]["lines"][0]["text"] = "测试"
        body["subtitles"]["lines"][0]["end_frame"] = 60

        data = client.post("/api/subtitles/preview.ass", json=body).json()
        events = dialog_lines(data["ass"])

        assert len(events) == 2                     # 两个字各自一条，不是擦除
        assert "\\clip(" not in data["ass"]

    def test_单行覆盖动画(self, client):
        body = payload(animation={"preset": "fade_in"})
        body["subtitles"]["lines"][0]["animation"] = {"preset": "slide_up"}

        data = client.post("/api/subtitles/preview.ass", json=body).json()

        assert "\\move(" in data["ass"]
        assert "\\alpha&HFF&" in data["ass"]      # 向上滑动自带前几帧淡入

    def test_逐行样式覆盖也在(self, client):
        body = payload()
        body["subtitles"]["lines"][0]["style_override"] = {"size_pct": 6.0,
                                                           "color": "#FF0000"}

        data = client.post("/api/subtitles/preview.ass", json=body).json()

        assert "\\fs" in data["ass"]
        assert "\\c&H000000FF" in data["ass"]     # ASS 是 BGR：红 = BGR 0000FF + 不透明 00

    def test_金粉带贴图位置(self, client, tmp_path):
        assets = tmp_path / "textures" / "gold"
        assets.mkdir(parents=True)
        (assets / "LZ_00000.png").write_bytes(b"fake-frame")
        body = payload(animation={"preset": "gold_in", "frames": 20})

        data = client.post("/api/subtitles/preview.ass", json=body).json()

        assert data["textures"]
        item = data["textures"][0]
        assert item["texture"] == "gold"
        assert item["frame_url"].endswith("/{index}")
        assert item["w"] > 0 and item["h"] > 0
        assert item["end_sec"] > item["start_sec"]

    def test_贴图帧可以取(self, client, tmp_path):
        assets = tmp_path / "textures" / "gold"
        assets.mkdir(parents=True)
        (assets / "LZ_00007.png").write_bytes(b"fake-frame")

        ok = client.get("/api/subtitles/texture/gold/7")
        missing = client.get("/api/subtitles/texture/gold/8")

        assert ok.status_code == 200
        assert missing.status_code == 404

    def test_没有字幕行也能出空文档(self, client):
        body = payload()
        body["subtitles"]["lines"] = []

        response = client.post("/api/subtitles/preview.ass", json=body)

        assert response.status_code == 200
        assert dialog_lines(response.json()["ass"]) == []

    def test_预设写错不挂_退成静态并提醒(self, client):
        response = client.post("/api/subtitles/preview.ass",
                               json=payload(animation={"preset": "没有这个"}))

        assert response.status_code == 200
        data = response.json()
        assert "\\t(" not in data["ass"]
        assert any("不认识的动画预设" in text for text in data["warnings"])

    def test_帧率乱写给422(self, client):
        body = payload()
        body["fps"] = "三十帧"

        response = client.post("/api/subtitles/preview.ass", json=body)

        assert response.status_code == 422
        assert "帧率" in response.json()["detail"]

    def test_画布太小给422(self, client):
        body = payload()
        body["canvas"] = {"w": 8, "h": 8}

        response = client.post("/api/subtitles/preview.ass", json=body)

        assert response.status_code == 422
        assert "画布" in response.json()["detail"]


class TestPreviewHuazi:
    def huazi_payload(self) -> dict:
        body = payload()
        body["subtitles"]["lines"][0]["huazi"] = {"style": "blue_red"}
        return body

    def wait_huazi(self, client, body: dict, timeout_sec: float = 15.0) -> dict:
        """花字改成后台栅格后，第一次请求只保证不阻塞 + 行留在 ASS，图要等下一轮。"""
        deadline = time.monotonic() + timeout_sec
        last = {}
        while time.monotonic() < deadline:
            last = client.post("/api/subtitles/preview.ass", json=body).json()
            if last.get("huazi"):
                return last
            assert last.get("huazi_pending") is True, "既没图也没 pending，说明兜底坏了"
            assert dialog_lines(last["ass"]), "花字 pending 时这一行必须留在 ASS 里"
            time.sleep(0.2)
        raise AssertionError(f"花字后台栅格超时：{last}")

    def wait_anim_huazi(self, client, body: dict, timeout_sec: float = 30.0) -> dict:
        """动画花字先给静态图顶着、烘好后才换成动画帧；这里等动画帧真的就绪。"""
        deadline = time.monotonic() + timeout_sec
        last = {}
        saw_static = False
        while time.monotonic() < deadline:
            last = client.post("/api/subtitles/preview.ass", json=body).json()
            items = last.get("huazi") or []
            if items and items[0].get("anim") is not None:
                assert saw_static, "动画帧就绪前必须先给静态花字顶着"
                return last
            if items:
                saw_static = True
                assert items[0].get("anim") is None
                assert dialog_lines(last["ass"]) == []
                assert last.get("huazi_pending") is True
            time.sleep(0.2)
        raise AssertionError(f"动画花字后台烘焙超时：{last}")

    def test_花字行不进ASS_并返回图片地址(self, client):
        data = self.wait_huazi(client, self.huazi_payload())

        assert dialog_lines(data["ass"]) == []
        assert len(data["huazi"]) == 1
        item = data["huazi"][0]
        assert item["style"] == "blue_red"
        assert item["image_url"].startswith("/api/subtitles/huazi/")
        assert item["end_sec"] > item["start_sec"]

    def test_图片取得回来(self, client):
        data = self.wait_huazi(client, self.huazi_payload())
        item = data["huazi"][0]

        response = client.get(item["image_url"])

        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"

    def test_没配样式表就退回普通字幕(self, plain_client):
        data = plain_client.post("/api/subtitles/preview.ass",
                                 json=self.huazi_payload()).json()

        assert data["huazi"] == []
        assert len(dialog_lines(data["ass"])) == 1

    def test_样式列表接口(self, client):
        data = client.get("/api/huazi/styles").json()

        assert data["available"] is True
        assert any(style["id"] == "blue_red" for style in data["styles"])

    def test_样式列表包含三套新花字(self, client):
        ids = {style["id"] for style in client.get("/api/huazi/styles").json()["styles"]}

        assert {"red3d", "orange_crack", "crack"} <= ids

    def test_动画花字也走后台_不堵请求(self, client):
        body = self.huazi_payload()
        body["subtitles"]["lines"][0]["animation"] = {"preset": "typewriter_1"}
        data = self.wait_anim_huazi(client, body, timeout_sec=30.0)

        item = data["huazi"][0]
        assert item["anim"] is not None
        assert item["anim"]["frame_count"] > 0

    def test_新花字没有贴图素材也能出图(self, client):
        """贴图是剪映素材、不进 git；缺了要退化成"没贴图"，不能崩。"""
        body = payload()
        body["subtitles"]["lines"][0]["huazi"] = {"style": "crack"}
        item = self.wait_huazi(client, body)["huazi"][0]

        response = client.get(item["image_url"])

        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"


class TestHuaziAnimationFallback:
    """动画花字还没烘好/烘失败：预览必须先用静态花字顶着，不能清空花字、退回 ASS 白字。"""

    def body(self) -> dict:
        data = payload()
        line = data["subtitles"]["lines"][0]
        line["huazi"] = {"style": "blue_red"}
        line["animation"] = {"preset": "fade_in", "frames": 15}
        return data

    def wait_for(self, client, body: dict, predicate, timeout_sec: float = 20.0) -> dict:
        deadline = time.monotonic() + timeout_sec
        last = {}
        while time.monotonic() < deadline:
            last = client.post("/api/subtitles/preview.ass", json=body).json()
            if predicate(last):
                return last
            time.sleep(0.2)
        raise AssertionError(f"等不到预期响应：{last}")

    def test_动画帧没烘好时_先给静态花字_该行不进ASS(self, client, monkeypatch):
        monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "cached",
                            lambda *args: None)
        monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "request",
                            lambda *args: None)
        monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "failed",
                            lambda *args: False)

        data = self.wait_for(client, self.body(), lambda d: bool(d.get("huazi")))

        item = data["huazi"][0]
        assert item.get("anim") is None            # 动画还没烘好：先静态花字
        assert data["huazi_pending"] is True       # 还要继续轮询等动画帧
        assert dialog_lines(data["ass"]) == []     # 不能再把这行留在 ASS（会叠字）

    def test_动画花字烘失败_先显示静态花字_并给提醒(self, client, monkeypatch):
        monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "cached",
                            lambda *args: None)
        monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "request",
                            lambda *args: None)
        monkeypatch.setattr(preview_subtitles.huazi_anim_preview_queue, "failed",
                            lambda *args: True)

        data = self.wait_for(
            client, self.body(),
            lambda d: bool(d.get("huazi")) and bool(d.get("warnings")))

        assert any("花字动画烘焙失败" in text for text in data["warnings"])
        assert data["huazi"][0].get("anim") is None
        assert data["huazi_pending"] is False      # 失败是终态，别再空轮询
        assert dialog_lines(data["ass"]) == []


class TestHuaziAnimQueueFailed:
    """队列的 failed() 只查 `_FAILED`，不改队列行为。"""

    def test_查失败状态(self, monkeypatch):
        from types import SimpleNamespace

        from server.infra.render import huazi_anim_preview_queue as queue

        baker = SimpleNamespace(key_of=lambda spec, preset: "k_abc")
        monkeypatch.setattr(queue, "_FAILED", {"k_abc"})
        assert queue.failed(baker, None, None) is True

        monkeypatch.setattr(queue, "_FAILED", set())
        assert queue.failed(baker, None, None) is False


class TestManualStyleSourceInPreview:
    """P1-3：预览和出片用同一套 manual 覆盖规则（前端会把 style_source 一起发）。"""

    def body_with(self, override: dict) -> dict:
        body = payload()
        body["subtitles"]["style_source"] = {"kind": "manual"}
        body["subtitles"]["lines"][0]["style_override"] = override
        return body

    def test_手调覆盖在预览里生效(self, client):
        data = client.post("/api/subtitles/preview.ass",
                           json=self.body_with({"color": "#FF0000",
                                                "_manual": True})).json()

        assert "\\c&H000000FF" in data["ass"]

    def test_量测覆盖在_manual_工程预览里不生效(self, client):
        data = client.post("/api/subtitles/preview.ass",
                           json=self.body_with({"color": "#FF0000"})).json()

        assert "\\c&H000000FF" not in data["ass"]

    def test_字段清单只让手调字段生效(self, client):
        data = client.post("/api/subtitles/preview.ass",
                           json=self.body_with({"color": "#FF0000",
                                                "size_pct": 8.0,
                                                "_manual": True,
                                                "_manual_fields": ["color"]})).json()

        assert "\\c&H000000FF" in data["ass"]
        assert "\\fs258" not in data["ass"]      # 8% 没写进清单：字号不动
        assert "\\fs141" in data["ass"]          # 还是工程样式的字号
