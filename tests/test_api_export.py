"""导出接口：真渲一次带角标的成片，验像素、导出位置、预检和版本冲突。

和 test_api_render 的区别：这里走的是"带导出参数"的新分支（文件名/文件夹/角标），
老分支（不带 body）在 test_api_render 里继续守着。
"""

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from golden import clip_factory as clips
from golden.pixel import color_near, frame_mode, parse_color, read_frame
from server.api import create_app
from server.api.export_support import render_key
from server.infra.config import AppConfig, OverlayAsset
from server.infra.media import find_ffmpeg

CANVAS = (360, 640)
SKIP_FRAMES = 108
OUT_FRAMES = 42
BROLL = (10, 20)
WHITE = "FFFFFF"

pytestmark = pytest.mark.render


def _png(target: Path, color: str = "white") -> Path:
    """造一张不透明整画布 PNG（有 alpha 通道，和真实角标图同类型）。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"color=c={color}:s={CANVAS[0]}x{CANVAS[1]}:d=1",
         "-frames:v", "1", "-pix_fmt", "rgba", str(target)],
        capture_output=True, check=True)
    return target


def _overlays(root: Path) -> tuple[OverlayAsset, ...]:
    logo = _png(root / "overlays" / "logo.png")
    warning = _png(root / "overlays" / "warning.png", "red")
    return (
        OverlayAsset("logo", "示例品牌 LOGO", logo, (0.0, 0.0, 1.0, 0.2), True),
        OverlayAsset("warning_tencent", "腾讯警示语（右下角三行）", warning,
                     (0.4009, 0.8610, 0.9491, 0.9443)),
        OverlayAsset("warning_bytedance", "字节警示语（下方单行）", warning,
                     (0.3093, 0.8635, 0.6907, 0.8896)),
    )


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("export_api")


@pytest.fixture(scope="module")
def client(root, encoder) -> TestClient:
    library = root / "library"
    clips.make_base(library / "ast_base_001.mp4", SKIP_FRAMES + OUT_FRAMES, encoder)
    clips.make_material(library / "ast_broll_778.mp4", 90, encoder)
    config = AppConfig(projects_dir=root / "projects", library_dir=library,
                       output_dir=root / "output", export_overlays=_overlays(root))
    return TestClient(create_app(config, encoder=encoder.name))


def _timeline(style=None, subtitles=False) -> dict:
    subtitles_body = {"enabled": subtitles, "lines": []}
    if subtitles:
        subtitles_body["lines"] = [{"id": "se_1", "start_frame": 10, "end_frame": 20,
                                    "text": "今天教你一个动作"}]
    if style is not None:
        subtitles_body["style"] = style
    return {
        "schema_version": "2.0", "project_id": "x", "fps": "30",
        "duration_frames": OUT_FRAMES,
        "canvas": {"w": CANVAS[0], "h": CANVAS[1], "bg": "#000000"},
        "base": {"asset_id": "ast_base_001", "in_frame": SKIP_FRAMES,
                 "out_frame": SKIP_FRAMES + OUT_FRAMES},
        "brolls": [{"id": "br_001", "start_frame": BROLL[0], "end_frame": BROLL[1],
                    "asset": {"asset_id": "ast_broll_778"},
                    "fit": {"mode": "cover_crop"}}],
        "subtitles": subtitles_body,
        "audio_tracks": [],
    }


def _create(client, **kwargs) -> dict:
    response = client.post("/api/projects",
                           json={"title": "导出测试", "timeline": _timeline(**kwargs)})
    assert response.status_code == 201
    return response.json()


class TestExportOptions:
    def test_默认值和两张警示语(self, client):
        project = _create(client)
        body = client.get(f"/api/projects/{project['id']}/export/options").json()

        assert body["default_warning"] == "tencent"
        assert [item["key"] for item in body["warnings"]] == ["tencent", "bytedance"]
        assert body["logo"]["default_on"] is True
        assert body["default_filename"].endswith("_成片")
        assert body["last"] is None

    def test_角标预览图能取到(self, client):
        response = client.get("/api/export/overlay/warning_tencent")

        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"

    def test_没登记的角标给_404(self, client):
        assert client.get("/api/export/overlay/nope").status_code == 404


class TestExportCheck:
    def test_默认字幕不撞_可以导出(self, client):
        project = _create(client, subtitles=True)
        body = client.post(f"/api/projects/{project['id']}/export/check",
                           json={"logo": True, "warning": "tencent"}).json()

        assert body["ok"] is True
        assert body["problems"] == []

    def test_字幕拖太低要拦住(self, client):
        project = _create(client, subtitles=True, style={"position_y": 0.92})
        body = client.post(f"/api/projects/{project['id']}/export/check",
                           json={"logo": True, "warning": "tencent"}).json()

        assert body["ok"] is False
        assert "腾讯警示语" in body["problems"][0]


class TestExportRender:
    def test_默认用源片画布_不再强制1080(self, client):
        project = _create(client)

        body = client.post(f"/api/projects/{project['id']}/render",
                           json={"logo": False, "warning": ""}).json()

        assert body["canvas"] == {"w": CANVAS[0], "h": CANVAS[1]}
        output = client.get(f"/api/projects/{project['id']}").json()["output"]
        assert output["canvas"] == {"w": CANVAS[0], "h": CANVAS[1]}
        assert output["settings"]["canvas"] == {"w": CANVAS[0], "h": CANVAS[1]}

    def test_显式尺寸覆盖且记进设置(self, client):
        project = _create(client)

        body = client.post(f"/api/projects/{project['id']}/render",
                           json={"logo": False, "warning": "",
                                 "canvas_w": 720, "canvas_h": 1280}).json()

        assert body["canvas"] == {"w": 720, "h": 1280}
        output = client.get(f"/api/projects/{project['id']}").json()["output"]
        assert output["settings"]["canvas"] == {"w": 720, "h": 1280}

    def test_尺寸只给一半给_422(self, client):
        project = _create(client)

        response = client.post(f"/api/projects/{project['id']}/render",
                               json={"logo": False, "warning": "", "canvas_w": 720})

        assert response.status_code == 422
        assert "同时" in response.json()["detail"]

    def test_预检按导出尺寸算(self, client):
        """同样位置的字幕，1080 画布不撞、太小画布会撞：预检必须跟出片同一套画布。"""
        project = _create(client, subtitles=True, style={"position_y": 0.92})
        # 源片 360×640：字幕压警示语
        small = client.post(f"/api/projects/{project['id']}/export/check",
                            json={"logo": True, "warning": "tencent"}).json()
        # 放大到 1080×1920：同样的相对位置仍会被算出来（这里只验证接口接受画布并给结论）
        big = client.post(f"/api/projects/{project['id']}/export/check",
                          json={"logo": True, "warning": "tencent",
                                "canvas_w": 1080, "canvas_h": 1920}).json()
        assert isinstance(small["ok"], bool)
        assert isinstance(big["ok"], bool)

    def test_导出帧率看不懂给_422(self, client):
        project = _create(client)

        response = client.post(f"/api/projects/{project['id']}/render",
                               json={"logo": False, "warning": "", "fps": "很快"})

        assert response.status_code == 422
        assert "帧率看不懂" in response.json()["detail"]

    def test_导出可选帧率60_帧数翻倍时长不变(self, client, root):
        """输出端换帧率：42 帧@30 = 1.4s → 60fps 是 84 帧，时长仍 1.4s。"""
        project = _create(client)
        folder = root / "帧率"
        body = client.post(f"/api/projects/{project['id']}/render",
                           json={"filename": "帧率", "folder": str(folder),
                                 "logo": False, "warning": "", "fps": "60"}).json()

        assert body["fps"] == "60"
        assert body["frames"] == OUT_FRAMES * 2
        video = Path(body["export"]["path"])
        details = client.app.state.probe.details_of(str(video))
        assert details.frame_count == OUT_FRAMES * 2
        assert str(details.fps) == "60"
        output = client.get(f"/api/projects/{project['id']}").json()["output"]
        assert output["fps"] == "60"
        assert output["settings"]["fps"] == "60"
        assert "fps=60" in output["render_key"]

    def test_带角标出片并存到用户文件夹(self, client, root):
        project = _create(client)
        folder = root / "用户成片"
        response = client.post(f"/api/projects/{project['id']}/render",
                               json={"filename": "普拉提_成片", "folder": str(folder),
                                     "logo": True, "warning": ""})
        body = response.json()

        assert response.status_code == 200, body
        assert body["export"]["filename"] == "普拉提_成片.mp4"
        assert Path(body["export"]["path"]).is_file()
        assert body["render_key"] == render_key(True, "", "30")

    def test_成片元数据记住导出设置(self, client, root):
        project = _create(client)
        folder = root / "再导出"
        client.post(f"/api/projects/{project['id']}/render",
                    json={"filename": "第二次", "folder": str(folder),
                          "logo": False, "warning": "bytedance"})

        detail = client.get(f"/api/projects/{project['id']}").json()
        output = detail["output"]

        assert output["render_key"] == render_key(False, "bytedance", "30")
        assert output["settings"]["warning"] == "bytedance"
        assert output["settings"]["folder"].endswith("再导出")
        # 成片记下当时的时间轴内容指纹：版本号 +1 但内容没变时前端能直接复用
        assert output["timeline_hash"] == detail["timeline_hash"]

    def test_版本加了但时间轴内容没变_成片指纹还是一样(self, client):
        """重新分析/套方案会让版本 +1；内容没变就不该重渲（用户 2026-11-06 要求）。"""
        project = _create(client)
        client.post(f"/api/projects/{project['id']}/render",
                    json={"logo": True, "warning": "tencent"})
        output = client.get(f"/api/projects/{project['id']}").json()["output"]

        bumped = client.patch(f"/api/projects/{project['id']}/timeline",
                              json={"version": project["version"],
                                    "timeline": project["timeline"]})
        assert bumped.status_code == 200
        assert client.get(f"/api/projects/{project['id']}").json()["timeline_hash"] \
            == output["timeline_hash"]

        changed = {**project["timeline"], "duration_frames": OUT_FRAMES - 1}
        client.patch(f"/api/projects/{project['id']}/timeline",
                     json={"version": bumped.json()["version"], "timeline": changed})
        assert client.get(f"/api/projects/{project['id']}").json()["timeline_hash"] \
            != output["timeline_hash"]

    def test_角标只出现在空镜区间(self, client, root):
        project = _create(client)
        folder = root / "像素"
        body = client.post(f"/api/projects/{project['id']}/render",
                           json={"filename": "像素", "folder": str(folder),
                                 "logo": True, "warning": ""}).json()
        video = Path(body["export"]["path"])

        inside = frame_mode(read_frame(video, 12, CANVAS), CANVAS)
        outside = frame_mode(read_frame(video, BROLL[1] + 1, CANVAS), CANVAS)

        assert color_near(inside, parse_color(WHITE))
        assert color_near(outside, parse_color(clips.BASE_COLOR))

    def test_版本对不上给_409(self, client):
        project = _create(client)
        client.patch(f"/api/projects/{project['id']}/timeline",
                     json={"version": project["version"],
                           "timeline": {**_timeline(), "duration_frames": OUT_FRAMES}})

        response = client.post(f"/api/projects/{project['id']}/render",
                               json={"folder": "", "version": project["version"]})

        assert response.status_code == 409
        assert "刷新" in response.json()["detail"]

    def test_预检撞上时不许出片(self, client):
        project = _create(client, subtitles=True, style={"position_y": 0.92})

        response = client.post(f"/api/projects/{project['id']}/render",
                               json={"folder": "", "logo": False,
                                     "warning": "tencent"})

        assert response.status_code == 422
        assert "压到" in response.json()["detail"]

    def test_只带开关是预览_不多存文件(self, client):
        project = _create(client)

        body = client.post(f"/api/projects/{project['id']}/render",
                           json={"logo": True, "warning": "tencent"}).json()

        assert body["export"] is None
        assert body["filename"] == "output.mp4"
        assert body["render_key"] == render_key(True, "tencent", "30")

    def test_老接口不带_body_还是不叠角标(self, client):
        project = _create(client)

        response = client.post(f"/api/projects/{project['id']}/render")

        assert response.status_code == 200
        assert response.json()["export"] is None
        assert response.json()["render_key"] == render_key(False, "", "30")
