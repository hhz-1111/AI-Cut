"""出片接口的测试：真造素材、真渲染、真下载。

这是阶段 1 的"第一个真实检查点"：**一份工程 JSON 发过去，回来的是一段能播的视频**。
所以这里不模拟任何东西，素材是真造的、ffmpeg 是真跑的、像素是真量的。

挂在 render 标记下（要跑 ffmpeg）。想跑快点：-m "not render"
"""

import pytest
from fastapi.testclient import TestClient
import numpy as np

from golden import clip_factory as clips
from golden.pixel import frame_shows, read_frame
from server.api import create_app
from server.infra.config import AppConfig
from server.infra.project.layout import output_dir as draft_output_dir

CANVAS = (360, 640)
SKIP_FRAMES = 108
OUT_FRAMES = 42
BROLL = (10, 20)

pytestmark = pytest.mark.render


@pytest.fixture(scope="module")
def app_with_library(tmp_path_factory, encoder):
    """造真素材 + 建应用，整套东西给下面所有用例共用。"""
    root = tmp_path_factory.mktemp("render_api")
    library = root / "library"
    clips.make_base(library / "ast_base_001.mp4", SKIP_FRAMES + OUT_FRAMES, encoder)
    clips.make_material(library / "ast_broll_778.mp4", 90, encoder)
    clips.make_bgm(library / "ast_bgm_001.mp4", SKIP_FRAMES + OUT_FRAMES, encoder)

    config = AppConfig(projects_dir=root / "projects", library_dir=library,
                       output_dir=root / "output")
    return create_app(config, encoder=encoder.name)


@pytest.fixture(scope="module")
def client(app_with_library) -> TestClient:
    return TestClient(app_with_library)


@pytest.fixture(scope="module")
def project(client) -> dict:
    """建一个指向真素材的工程。"""
    response = client.post("/api/projects", json={"title": "出片测试",
                                                 "timeline": _timeline()})
    assert response.status_code == 201
    return response.json()


@pytest.fixture(scope="module")
def rendered(client, project) -> dict:
    """出一次片。整组用例共用这一份，不用每条都重渲。"""
    response = client.post(f"/api/projects/{project['id']}/render")
    assert response.status_code == 200, response.text
    return response.json()


def _timeline() -> dict:
    return {
        "schema_version": "2.0",
        "project_id": "会被接口对齐掉",
        "fps": "30",
        "duration_frames": OUT_FRAMES,
        "canvas": {"w": CANVAS[0], "h": CANVAS[1], "bg": "#000000"},
        "base": {"asset_id": "ast_base_001", "in_frame": SKIP_FRAMES,
                 "out_frame": SKIP_FRAMES + OUT_FRAMES},
        "brolls": [{
            "id": "br_001", "start_frame": BROLL[0], "end_frame": BROLL[1],
            "asset": {"asset_id": "ast_broll_778"}, "fit": {"mode": "cover_crop"},
        }],
        "subtitles": {"enabled": False, "lines": []},
        "audio_tracks": [{
            "id": "bgm_001", "kind": "bgm", "asset_id": "ast_bgm_001",
            "start_frame": 0, "end_frame": OUT_FRAMES, "gain_db": -18.0,
        }],
    }


class TestRenderEndpoint:
    def test_出片成功(self, rendered):
        assert rendered["filename"] == "output.mp4"
        assert rendered["frames"] == OUT_FRAMES

    def test_源片有尾部_只按out_frame截断(self, client):
        """源片比 out_frame 长时，不能把尾巴渲进来（总时长不变）。"""
        timeline = _timeline()
        timeline["duration_frames"] = 12
        timeline["base"]["out_frame"] = SKIP_FRAMES + 12
        timeline["brolls"] = []
        timeline["audio_tracks"] = []
        project = client.post("/api/projects",
                              json={"title": "裁尾", "timeline": timeline}).json()

        response = client.post(f"/api/projects/{project['id']}/render")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["frames"] == 12

        output = draft_output_dir(client.app.state.config.projects_dir, project["id"]) / "output.mp4"
        details = client.app.state.probe.details_of(output)
        assert details.frame_count == 12

    def test_分段渲染只出这一段(self, client, project):
        from pathlib import Path

        response = client.post(f"/api/projects/{project['id']}/render/segment",
                               json={"start_frame": 10, "end_frame": 30})

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["frames"] == 20
        assert body["canvas"] == {"w": CANVAS[0], "h": CANVAS[1]}
        output = Path(body["output"])
        assert output.is_file()
        details = client.app.state.probe.details_of(output)
        assert details.frame_count == 20

        served = client.get(f"/api/projects/{project['id']}/render/segment/file",
                            params={"start_frame": 10, "end_frame": 30})
        assert served.status_code == 200
        assert served.headers["content-type"] == "video/mp4"

        again = client.post(f"/api/projects/{project['id']}/render/segment",
                            json={"start_frame": 10, "end_frame": 30})
        assert again.status_code == 200
        assert again.json()["elapsed_sec"] == 0.0
        assert "复用" in again.json()["warnings"][0]
        assert again.json()["output"] == body["output"]

    def test_分段画面和整片对应帧一致(self, client, project, rendered):
        """片段不是“另渲一版”，必须就是整片第 10~30 帧那一段。"""
        segment = (draft_output_dir(client.app.state.config.projects_dir, project["id"])
                   / "work" / "seg_10_30" / "output.mp4")
        response = client.post(f"/api/projects/{project['id']}/render/segment",
                               json={"start_frame": 10, "end_frame": 30})
        assert response.status_code == 200, response.text
        full = draft_output_dir(client.app.state.config.projects_dir, project["id"]) / "output.mp4"

        for offset in (0, 5, 10, 19):
            a = np.frombuffer(read_frame(full, 10 + offset, CANVAS), np.uint8).astype(np.int16)
            b = np.frombuffer(read_frame(segment, offset, CANVAS), np.uint8).astype(np.int16)
            assert a.shape == b.shape
            assert np.abs(a - b).mean() < 12

    def test_分段范围超界给422(self, client, project):
        response = client.post(f"/api/projects/{project['id']}/render/segment",
                               json={"start_frame": 10, "end_frame": 999})
        assert response.status_code == 422
        assert "片段范围" in response.json()["detail"]

    def test_BGM从中间开始也能出片(self, client):
        """BGM start>0 以前会被静默丢掉；现在应该 adelay 后正常混入。"""
        timeline = _timeline()
        timeline["audio_tracks"][0]["start_frame"] = 5
        timeline["audio_tracks"][0]["end_frame"] = 30
        project = client.post("/api/projects",
                              json={"title": "BGM偏移", "timeline": timeline}).json()

        response = client.post(f"/api/projects/{project['id']}/render")
        assert response.status_code == 200, response.text
        output = draft_output_dir(client.app.state.config.projects_dir, project["id"]) / "output.mp4"
        assert client.app.state.probe.details_of(output).has_audio

    def test_打开项目会预热代理(self, client, project):
        response = client.post(f"/api/projects/{project['id']}/proxy/prewarm")

        assert response.status_code == 200
        assert response.json()["queued"] >= 1

    def test_分段渲染带BGM也能出片(self, client):
        timeline = _timeline()
        project = client.post("/api/projects",
                              json={"title": "分段BGM", "timeline": timeline}).json()

        response = client.post(f"/api/projects/{project['id']}/render/segment",
                               json={"start_frame": 10, "end_frame": 30})
        assert response.status_code == 200, response.text
        segment = draft_output_dir(client.app.state.config.projects_dir, project["id"]) / "work" / "seg_10_30" / "output.mp4"
        assert segment.is_file()
        assert client.app.state.probe.details_of(segment).has_audio

    def test_带出画布尺寸(self, rendered):
        assert rendered["canvas"] == {"w": CANVAS[0], "h": CANVAS[1]}

    def test_带出耗时和文件大小(self, rendered):
        assert rendered["elapsed_sec"] > 0
        assert rendered["size_bytes"] > 0

    def test_成片文件真的落盘了(self, rendered):
        from pathlib import Path

        assert Path(rendered["output"]).is_file()

    def test_工程状态变成已完成(self, client, project, rendered):
        assert client.get(f"/api/projects/{project['id']}").json()["status"] == "done"

    def test_成片记在工程上(self, client, project, rendered):
        """前端要知道去哪取片子。"""
        body = client.get(f"/api/projects/{project['id']}").json()

        assert body["output"]["path"] == "output.mp4"

    def test_干净的工程不给提醒(self, rendered):
        """这个工程没有不支持的设置，不该刷提醒出来。"""
        assert rendered["warnings"] == []


class TestReusableOutput:
    """成片复用：工程里要记下"这版时间轴出过片"，前端才不用重复渲染。

    用户导出后关掉页面、下次再进来，日志里同一条片子连续 POST /render 了两次。
    根因就是 output 里只有 path，前端没法判断"这一版已经出过片"。
    """

    def test_成片版本等于渲染前的工程版本(self, client, project, rendered):
        output = client.get(f"/api/projects/{project['id']}").json()["output"]

        assert output["version"] == project["version"]

    def test_成片元数据字段齐全(self, client, project, rendered):
        output = client.get(f"/api/projects/{project['id']}").json()["output"]

        assert output["path"] == "output.mp4"
        assert output["filename"] == "output.mp4"
        assert output["frames"] == OUT_FRAMES
        assert output["canvas"] == {"w": CANVAS[0], "h": CANVAS[1]}
        assert output["elapsed_sec"] > 0
        assert output["size_bytes"] > 0
        assert output["warnings"] == []


class TestOutputDownload:
    def test_能下载成片(self, client, project, rendered):
        response = client.get(f"/api/projects/{project['id']}/output")

        assert response.status_code == 200
        assert response.headers["content-type"] == "video/mp4"

    def test_下载到的就是那个文件(self, client, project, rendered):
        from pathlib import Path

        response = client.get(f"/api/projects/{project['id']}/output")

        assert len(response.content) == Path(rendered["output"]).stat().st_size

    def test_没出过片的工程取不到(self, client):
        created = client.post("/api/projects", json={"title": "没出过",
                                                    "timeline": _timeline()}).json()

        response = client.get(f"/api/projects/{created['id']}/output")

        assert response.status_code == 404
        assert "还没出过片" in response.json()["detail"]

    def test_工程不存在给_404(self, client):
        assert client.get("/api/projects/prj_000000000000/output").status_code == 404


class TestRenderPixels:
    """量像素 —— 这才是"片子对不对"，前面的字段都对也可能画面是错的。"""

    def test_空镜第一帧换掉了(self, client, project, rendered):
        output = _download(client, project)

        assert frame_shows(output, BROLL[0], CANVAS, clips.MATERIAL_COLOR)

    def test_空镜前一帧还是原画面(self, client, project, rendered):
        output = _download(client, project)

        assert frame_shows(output, BROLL[0] - 1, CANVAS, clips.BASE_COLOR)

    def test_空镜后一帧换回来(self, client, project, rendered):
        output = _download(client, project)

        assert frame_shows(output, BROLL[1], CANVAS, clips.BASE_COLOR)


class TestRenderErrors:
    def test_工程不存在给_404(self, client):
        response = client.post("/api/projects/prj_000000000000/render")

        assert response.status_code == 404

    def test_素材不在库里给_422_并说人话(self, tmp_path, encoder):
        """素材没放好是最常见的失败，报错必须让人知道缺哪个。"""
        root = tmp_path / "app"
        config = AppConfig(projects_dir=root / "projects",
                           library_dir=root / "空的素材库",
                           output_dir=root / "output")
        client = TestClient(create_app(config, encoder=encoder.name))
        created = client.post("/api/projects",
                              json={"title": "缺素材", "timeline": _timeline()}).json()

        response = client.post(f"/api/projects/{created['id']}/render")

        assert response.status_code == 422
        assert "ast_base_001" in response.json()["detail"]

    def test_失败之后工程状态是失败(self, tmp_path, encoder):
        root = tmp_path / "app"
        config = AppConfig(projects_dir=root / "projects",
                           library_dir=root / "空的素材库",
                           output_dir=root / "output")
        client = TestClient(create_app(config, encoder=encoder.name))
        created = client.post("/api/projects",
                              json={"title": "缺素材", "timeline": _timeline()}).json()
        client.post(f"/api/projects/{created['id']}/render")

        body = client.get(f"/api/projects/{created['id']}").json()
        assert body["status"] == "failed"

    def test_没素材的工程给_422(self, client):
        empty = _timeline()
        empty["base"] = {}
        empty["brolls"] = []
        empty["audio_tracks"] = []
        created = client.post("/api/projects",
                              json={"title": "空的", "timeline": empty}).json()

        response = client.post(f"/api/projects/{created['id']}/render")

        assert response.status_code == 422
        assert "素材" in response.json()["detail"]


def _download(client, project):
    """把成片下到临时文件里，好让 golden 的量像素工具去读。"""
    import tempfile
    from pathlib import Path

    target = Path(tempfile.mkdtemp()) / "got.mp4"
    target.write_bytes(client.get(f"/api/projects/{project['id']}/output").content)
    return target
