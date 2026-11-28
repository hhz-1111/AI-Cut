"""选源片 + 素材库列表的测试（不跑 ffmpeg）。

"选源片"是新工程建完后的第一步，也是**唯一会自动改时间轴**的动作，
所以要盯紧：画布、长度、**工程帧率**（2026-11-14 起空工程第一次上传时
跟着源片）都在这里定；已有内容/再次换源片不改帧率。

探测和素材库都用假的注入进去 —— 这些用例测的是业务规则，
不该为了它去跑 ffprobe、去造真文件。
"""

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import DETAILS, FakeProbe, make_resolver
from server.api import create_app
from server.domain.render.rules import TimelineToPlanError
from server.domain.render.sources import apply_source
from server.domain.timeline import Timeline
from server.infra.config import AppConfig


def empty_timeline() -> dict:
    return {"schema_version": "2.0", "project_id": "", "fps": "30",
            "duration_frames": 0, "canvas": {}, "base": {}, "brolls": [],
            "subtitles": {"enabled": False, "lines": []}, "audio_tracks": []}


def project_timeline() -> Timeline:
    return Timeline.from_dict(empty_timeline())


@pytest.fixture
def client(tmp_path) -> TestClient:
    app = create_app(_config(tmp_path / "app"))
    # 换掉探测和素材库：这两样要碰真文件，而这里只想验规则
    app.state.probe = FakeProbe(dict(DETAILS))
    app.state.library_factory = lambda asset_ids: make_resolver()
    return TestClient(app)


def _config(root) -> AppConfig:
    return AppConfig(projects_dir=root / "projects", library_dir=root / "library",
                     output_dir=root / "output")


class TestApplySource:
    def test_填好源片(self):
        timeline = project_timeline()

        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(DETAILS), 630)

        assert timeline.base["asset_id"] == "ast_base"
        assert timeline.base["in_frame"] == 630
        assert timeline.base["out_frame"] == 900

    def test_成片长度等于源片减起点(self):
        """覆盖式剪辑：总时长 = 源片可用长度，不重算。"""
        timeline = project_timeline()

        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(DETAILS), 630)

        assert timeline.duration_frames == 270

    def test_画布跟着源片走(self):
        """定案：画布默认用源片尺寸。源片是竖屏就得是竖屏，别按 1080x1920 硬撑。"""
        timeline = project_timeline()

        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(DETAILS), 0)

        assert (timeline.canvas["w"], timeline.canvas["h"]) == (720, 1280)

    def test_新工程帧率跟着源片走(self):
        """2026-11-14 用户决定：新工程帧率 = 上传片子的帧率。

        900 帧 @29.97（30000/1001）= 30.03 秒；工程 fps 相同，时长正好 900 帧，
        不再是 2026-11-13 那套"保持 30fps → 901 帧"。
        """
        timeline = project_timeline()
        details = dict(DETAILS)
        details["ast_base"] = type(DETAILS["ast_base"])(
            width=720, height=1280, frame_count=900, has_audio=True,
            has_video=True, fps="29.97")

        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(details), 0)

        assert str(timeline.fps) == "30000/1001"
        assert timeline.base["source_fps"] == "30000/1001"
        assert timeline.duration_frames == 900

    def test_25fps源片_工程就是25fps(self):
        timeline = project_timeline()
        details = dict(DETAILS)
        details["ast_base"] = type(DETAILS["ast_base"])(
            width=720, height=1280, frame_count=1445, has_audio=True,
            has_video=True, fps="25")

        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(details), 0)

        assert str(timeline.fps) == "25"
        assert timeline.duration_frames == 1445

    def test_已有内容的老工程_换源片不改帧率(self):
        """帧号是工程帧口径：改 fps 等于把已排好的空镜/字幕全错位，绝不动。"""
        timeline = project_timeline()
        timeline.brolls = [_broll(100, 200)]
        details = dict(DETAILS)
        details["ast_base"] = type(DETAILS["ast_base"])(
            width=720, height=1280, frame_count=900, has_audio=True,
            has_video=True, fps="25")

        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(details), 0)

        assert str(timeline.fps) == "30"
        assert timeline.duration_frames == 1080

    def test_开关关掉_退回固定30(self, monkeypatch):
        monkeypatch.setenv("CUT_PROJECT_FPS_FROM_SOURCE", "0")
        timeline = project_timeline()
        details = dict(DETAILS)
        details["ast_base"] = type(DETAILS["ast_base"])(
            width=720, height=1280, frame_count=900, has_audio=True,
            has_video=True, fps="25")

        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(details), 0)

        assert str(timeline.fps) == "30"
        assert timeline.base["source_fps"] == "25"

    def test_没画面的素材当不了源片(self):
        timeline = project_timeline()

        with pytest.raises(TimelineToPlanError) as err:
            apply_source(timeline, "ast_音频当视频用", make_resolver(), FakeProbe(DETAILS), 0)

        assert "没有画面" in str(err.value)

    def test_素材库里没有要说人话(self):
        timeline = project_timeline()

        with pytest.raises(TimelineToPlanError) as err:
            apply_source(timeline, "ast_没有", make_resolver(), FakeProbe(DETAILS), 0)

        assert "找不到" in str(err.value)

    def test_起点超出片长要拦住(self):
        timeline = project_timeline()

        with pytest.raises(TimelineToPlanError) as err:
            apply_source(timeline, "ast_base", make_resolver(), FakeProbe(DETAILS), 99999)

        assert "超出了片子长度" in str(err.value)

    def test_起点是负数要拦住(self):
        timeline = project_timeline()

        with pytest.raises(TimelineToPlanError):
            apply_source(timeline, "ast_base", make_resolver(), FakeProbe(DETAILS), -5)

    def test_换源片会把越界的空镜收回来(self):
        """换成更短的片子之后，原来的空镜不能留着越界 —— 渲染时会直接报错。"""
        timeline = project_timeline()
        timeline.brolls = [_broll(800, 900)]

        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(DETAILS), 630)

        assert timeline.duration_frames == 270
        assert timeline.brolls[0].end_frame <= 270


def _broll(start: int, end: int):
    from server.domain.timeline import Broll

    return Broll(id="br_1", start_frame=start, end_frame=end,
                 asset={"asset_id": "ast_broll"})


class TestAssetList:
    def test_素材库是空的就给空列表(self, tmp_path):
        """库还没建的时候，界面该显示"把片子放进来"，而不是一个错。"""
        client = TestClient(create_app(_config(tmp_path / "app")))

        response = client.get("/api/assets")

        assert response.status_code == 200
        assert response.json() == []


class TestSetSourceEndpoint:
    def test_给工程指定源片(self, client):
        created = _create(client)

        response = client.post(f"/api/projects/{created['id']}/source",
                               json={"asset_id": "ast_base", "start_frame": 100})

        assert response.status_code == 200
        assert response.json()["duration_frames"] == 800
        assert response.json()["canvas"]["w"] == 720

    def test_上传25fps源片_接口回来的工程帧率就是25(self, tmp_path):
        app = create_app(_config(tmp_path / "app"))
        details = dict(DETAILS)
        details["ast_base"] = type(DETAILS["ast_base"])(
            width=720, height=1280, frame_count=1445, has_audio=True,
            has_video=True, fps="25")
        app.state.probe = FakeProbe(details)
        app.state.library_factory = lambda asset_ids: make_resolver()
        client = TestClient(app)
        created = _create(client)

        body = client.post(f"/api/projects/{created['id']}/source",
                           json={"asset_id": "ast_base", "start_frame": 0}).json()

        assert body["fps"] == "25"
        assert body["duration_frames"] == 1445

    def test_存下去之后详情里看得到(self, client):
        created = _create(client)
        client.post(f"/api/projects/{created['id']}/source",
                    json={"asset_id": "ast_base", "start_frame": 630})

        detail = client.get(f"/api/projects/{created['id']}").json()

        assert detail["timeline"]["base"]["asset_id"] == "ast_base"
        assert detail["timeline"]["duration_frames"] == 270

    def test_换源片会把版本号推上去(self, client):
        """前端要拿新版本号去存下一次，不然下次保存会撞冲突。"""
        created = _create(client)

        response = client.post(f"/api/projects/{created['id']}/source",
                               json={"asset_id": "ast_base", "start_frame": 0})

        assert response.json()["version"] == created["version"] + 1

    def test_素材不存在给_422(self, client):
        created = _create(client)

        response = client.post(f"/api/projects/{created['id']}/source",
                               json={"asset_id": "ast_没有", "start_frame": 0})

        assert response.status_code == 422
        assert "找不到" in response.json()["detail"]

    def test_工程不存在给_404(self, client):
        response = client.post("/api/projects/prj_000000000000/source",
                               json={"asset_id": "ast_base", "start_frame": 0})

        assert response.status_code == 404


def _create(client: TestClient) -> dict:
    response = client.post("/api/projects",
                           json={"title": "选源片测试", "timeline": empty_timeline()})
    assert response.status_code == 201
    return response.json()
