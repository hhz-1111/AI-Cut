"""上传后自动读懂素材的契约：上传不等 AI、状态可查、失败能手动重读。

这里锁的是 2026-11-05 用户报的三个问题：
  1. 配了 key 时上传回 500，但文件其实已经进库；
  2. AI 没读成功时没有任何"再读一次"的入口；
  3. 上传接口把读画面的十几秒也算进去，看起来像卡住。
"""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.api import material_profile
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig
from server.infra.video.vision import VisionUnavailable

CATALOG = {"projects": [
    {"id": "普拉提", "teacher": "示例老师甲", "categories": {
        "痛点": {"note": "久坐酸痛、肩颈不舒服", "short": "痛点"}}},
]}

PROFILE = {"summary": "老师带学员练动作", "tags": ["练习"], "on_screen_text": "",
           "people": "2人", "roles": "老师+学员", "scene_scale": "中景",
           "setting": "教室", "action": "带练", "intents": ["动作教学"]}


def _app(tmp_path, key: str = "fake-key"):
    return create_app(AppConfig(
        projects_dir=tmp_path / "projects", library_dir=tmp_path / "library",
        output_dir=tmp_path / "output", projects=ProjectCatalog.from_dict(CATALOG),
        vision_api_key=key))


def _upload(client, clip: bytes, name: str = "久坐.mp4") -> dict:
    response = client.post("/api/materials/upload",
                           data={"project": "普拉提", "category": "痛点"},
                           files={"file": (name, clip, "video/mp4")})
    assert response.status_code == 201, response.text
    return response.json()


def _states(client, asset_ids: list[str]) -> dict:
    params = [("asset_ids", asset_id) for asset_id in asset_ids]
    return client.get("/api/materials/profile-status", params=params).json()


def _wait_state(client, asset_ids: list[str], wanted: set[str], timeout: float = 10) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        states = _states(client, asset_ids)
        if all(states.get(asset_id, {}).get("state") in wanted for asset_id in asset_ids):
            return states
        time.sleep(0.05)
    raise AssertionError(f"等不到状态 {wanted}：{_states(client, asset_ids)}")


@pytest.fixture()
def clip(clip_factory) -> bytes:
    return clip_factory("久坐.mp4", "CC0000", 30).read_bytes()


class TestUploadDoesNotWaitForAi:
    def test_上传马上返回_AI在后台读(self, tmp_path, clip, monkeypatch):
        release = threading.Event()
        monkeypatch.setattr(material_profile, "read_visual",
                            lambda path, key="", **_: release.wait(10) and PROFILE)
        client = TestClient(_app(tmp_path))

        started = time.time()
        item = _upload(client, clip)
        elapsed = time.time() - started

        assert elapsed < 2.0, f"上传等了 {elapsed:.1f} 秒，AI 不该挡在上传路上"
        assert _states(client, [item["asset_id"]])[item["asset_id"]]["state"] == "running"
        release.set()
        _wait_state(client, [item["asset_id"]], {"done"})

    def test_AI失败也算上传成功_状态说清原因(self, tmp_path, clip, monkeypatch):
        def boom(path, key="", **_):
            raise VisionUnavailable("额度用完了")

        monkeypatch.setattr(material_profile, "read_visual", boom)
        client = TestClient(_app(tmp_path))

        item = _upload(client, clip)

        state = _wait_state(client, [item["asset_id"]], {"failed"})[item["asset_id"]]
        assert "额度" in state["error"]
        assert (tmp_path / "library/普拉提/痛点/久坐.mp4").is_file()

    def test_同内容只读一次(self, tmp_path, clip, monkeypatch):
        calls = []

        def read(path, key="", **_):
            calls.append(path)
            time.sleep(0.1)
            return PROFILE

        monkeypatch.setattr(material_profile, "read_visual", read)
        client = TestClient(_app(tmp_path))

        first = _upload(client, clip)
        second = _upload(client, clip, name="另一条.mp4")

        _wait_state(client, [first["asset_id"], second["asset_id"]], {"done"})
        assert len(calls) == 1, f"同一段内容问了 {len(calls)} 次模型"


class TestManualReprofile:
    def test_失败后手动重读能补上画像(self, tmp_path, clip, monkeypatch):
        monkeypatch.setattr(material_profile, "read_visual",
                            lambda path, key="", **_: {})
        client = TestClient(_app(tmp_path))
        item = _upload(client, clip)
        _wait_state(client, [item["asset_id"]], {"failed"})

        monkeypatch.setattr(material_profile, "read_visual",
                            lambda path, key="", **_: PROFILE)
        response = client.post(f"/api/materials/{item['asset_id']}/profile")

        assert response.status_code == 200
        assert response.json()["queued"] is True
        _wait_state(client, [item["asset_id"]], {"done"})
        cache = tmp_path / "materials_profile.json"
        assert item["content_hash"] in cache.read_text(encoding="utf-8")

    def test_没配key上传不调模型_状态是idle(self, tmp_path, clip, monkeypatch):
        def should_not_call(path, key="", **_):
            raise AssertionError("没 key 不该去调模型")

        monkeypatch.setattr(material_profile, "read_visual", should_not_call)
        client = TestClient(_app(tmp_path, key=""))
        item = _upload(client, clip)

        assert _states(client, [item["asset_id"]])[item["asset_id"]]["state"] == "idle"
        assert client.post(f"/api/materials/{item['asset_id']}/profile").status_code == 422


class TestDoneAndIdle:
    def test_读完是done_没读过的是idle(self, tmp_path, clip, clip_factory, monkeypatch):
        monkeypatch.setattr(material_profile, "read_visual",
                            lambda path, key="", **_: PROFILE)
        client = TestClient(_app(tmp_path))
        item = _upload(client, clip)
        _wait_state(client, [item["asset_id"]], {"done"})

        other = clip_factory("没读过.mp4", "00CC00", 30)
        target = tmp_path / "library/普拉提/痛点" / other.name
        target.write_bytes(other.read_bytes())

        states = _states(client, [item["asset_id"], "普拉提/痛点/没读过"])
        assert states[item["asset_id"]]["state"] == "done"
        assert states["普拉提/痛点/没读过"]["state"] == "idle"


class TestKeyReload:
    def test_界面改完key_后台马上能用(self, tmp_path, clip, monkeypatch):
        """设置页保存 key 会换一份配置；后台画像不能还拿着启动时那份。"""
        monkeypatch.setattr(material_profile, "read_visual",
                            lambda path, key="", **_: PROFILE)
        client = TestClient(_app(tmp_path, key=""))

        assert client.put("/api/settings/vision", json={"key": "sk-qa"}).status_code == 200
        item = _upload(client, clip)

        _wait_state(client, [item["asset_id"]], {"done"})

