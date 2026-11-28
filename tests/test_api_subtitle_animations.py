"""字幕动画接口：预设列表（面板下拉 + 前端预览都用它）。

盯三件事：
  1. 预设表配了 → 13 个动画全给出来，关键帧/缓动/时长策略都在
  2. 预设表没配 → 空表 + 默认策略，前端按"没有动画"处理，不报错
  3. 时间轴里写 `subtitles.animation` 能存能读（PATCH 不被字段白名单拦）
"""

from pathlib import Path

from fastapi.testclient import TestClient

from server.api import create_app
from server.infra.config import AppConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG = REPO_ROOT / "config" / "text_animations.json"


def client(tmp_path, animations_file=CONFIG) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output",
                       text_animations_file=animations_file)
    return TestClient(create_app(config))


class TestCatalogEndpoint:
    def test_预设表配了就给全(self, tmp_path):
        data = client(tmp_path).get("/api/subtitle-animations").json()

        assert len(data["presets"]) == 13
        names = [preset["name"] for preset in data["presets"]]
        assert "波浪弹入" in names and "打字机 I" in names
        assert "弹簧" in names and "金粉飘落" in names and "冰雪飘动" in names

    def test_时长策略是新口径(self, tmp_path):
        """最短 0 秒（=不播），最长由这一行自己的时长决定，policy 只是兼容信息。"""
        policy = client(tmp_path).get("/api/subtitle-animations").json()["policy"]

        assert policy == {"min_sec": 0.0, "max_sec": 0.7,
                          "default_sec": 0.5, "min_hold_frames": 0}

    def test_每个预设都带关键帧和缓动(self, tmp_path):
        presets = client(tmp_path).get("/api/subtitle-animations").json()["presets"]

        for preset in presets:
            assert preset["id"] and preset["name"]
            # 打字机是"到点直接出现"、金粉/冰雪是贴图+逐字淡入，都没有关键帧
            if preset.get("char_reveal") or preset.get("texture"):
                continue
            assert preset["tracks"], f"{preset['name']} 没有轨道"
            for keys in preset["tracks"].values():
                assert keys[0]["at"] == 0.0 and keys[-1]["at"] == 1.0

    def test_弹入的关键帧和剪映读出来的一致(self, tmp_path):
        presets = client(tmp_path).get("/api/subtitle-animations").json()["presets"]
        pop = next(item for item in presets if item["id"] == "pop_in")

        scale = pop["tracks"]["scale"]
        assert [key["value"] for key in scale] == [0.0, 1.1, 1.0]
        assert scale[1]["ease"] == [0.2, 0.0, 0.13, 1.0]

    def test_逐字预设带_逐字节奏(self, tmp_path):
        presets = client(tmp_path).get("/api/subtitle-animations").json()["presets"]
        wave = next(item for item in presets if item["id"] == "wave_in")

        assert wave["per_char"] == {"char_ratio": 0.5, "spread": 0.5}
        assert wave["max_sec"] == 2.0

    def test_预设表没配就返回空表(self, tmp_path):
        data = client(tmp_path, animations_file=None).get(
            "/api/subtitle-animations").json()

        assert data["presets"] == []
        assert data["policy"]["default_sec"] == 0.5


class TestTimelineSave:
    def test_动画设置能存能读(self, tmp_path):
        api = client(tmp_path)
        created = api.post("/api/projects", json={
            "title": "动画测试",
            "timeline": {
                "schema_version": "2.0", "fps": "30", "duration_frames": 300,
                "canvas": {"w": 1080, "h": 1920},
                "subtitles": {
                    "enabled": True,
                    "animation": {"preset": "fade_in", "frames": 15},
                    "lines": [{"id": "s1", "start_frame": 0, "end_frame": 60,
                               "text": "你好",
                               "animation": {"preset": "slide_up"}}],
                },
            },
        })
        assert created.status_code == 201
        project_id = created.json()["id"]

        detail = api.get(f"/api/projects/{project_id}").json()

        subtitles = detail["timeline"]["subtitles"]
        assert subtitles["animation"] == {"preset": "fade_in", "frames": 15}
        assert subtitles["lines"][0]["animation"] == {"preset": "slide_up"}

    def test_0帧动画能存能读(self, tmp_path):
        """frames=0 合法：时间轴要原样保留 preset+0，面板才能继续显示选中的预设。"""
        api = client(tmp_path)
        created = api.post("/api/projects", json={
            "title": "0帧动画",
            "timeline": {
                "schema_version": "2.0", "fps": "30", "duration_frames": 300,
                "canvas": {"w": 1080, "h": 1920},
                "subtitles": {
                    "enabled": True,
                    "animation": {"preset": "fade_in", "frames": 0},
                    "lines": [{"id": "s1", "start_frame": 0, "end_frame": 60,
                               "text": "不播动画"}],
                },
            },
        })
        assert created.status_code == 201

        detail = api.get(f"/api/projects/{created.json()['id']}").json()

        assert detail["timeline"]["subtitles"]["animation"] == {
            "preset": "fade_in", "frames": 0}
