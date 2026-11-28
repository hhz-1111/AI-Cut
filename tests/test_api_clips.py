"""剪辑接口（POST /projects/{id}/clips）的契约测试。

不跑 ffmpeg：素材是假的（MapAssetResolver + FakeProbe），只看接口行为和落盘结果。
盯的是：切点写进去、成片时长变短、越界的空镜收回来、字幕怎么重排、
磁吸关（留空档）直接 400、版本冲突 409。
"""

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import FakeProbe
from server.api import create_app
from server.domain.render.assets import MapAssetResolver
from server.infra.config import AppConfig

PATHS = {"ast_base": "/fake/ast_base.mp4", "ast_broll": "/fake/ast_broll.mp4"}


def _timeline() -> dict:
    """一条 600 帧的片子：一条跨到片尾的空镜 + 四条字幕。"""
    return {
        "schema_version": "2.0", "project_id": "", "fps": "30",
        "duration_frames": 600,
        "canvas": {"w": 720, "h": 1280, "bg": "black"},
        "base": {"asset_id": "ast_base", "in_frame": 0, "out_frame": 600},
        "brolls": [{"id": "br_1", "start_frame": 100, "end_frame": 590,
                    "asset": {"asset_id": "ast_broll", "src_in_frame": 0},
                    "fit": {"mode": "cover_crop"}}],
        "subtitles": {"enabled": True, "lines": [
            {"id": "sub_00", "start_frame": 0, "end_frame": 60, "text": "第一句"},
            {"id": "sub_25", "start_frame": 250, "end_frame": 350, "text": "第二句"},
            {"id": "sub_40", "start_frame": 400, "end_frame": 470, "text": "第三句"},
            {"id": "sub_54", "start_frame": 540, "end_frame": 600, "text": "第四句"},
        ]},
        "audio_tracks": [],
    }


def _clips(*items) -> list[dict]:
    return [dict(zip(("timeline_start", "timeline_end", "source_in", "source_out"),
                     item)) for item in items]


#: 成片 0~300 = 源片 0~300；成片 300~480 = 源片 420~600（中间删了 120 帧）
DELETED = _clips((0, 300, 0, 300), (300, 480, 420, 600))


@pytest.fixture
def client(tmp_path) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    app = create_app(config)
    app.state.probe = FakeProbe()
    app.state.library_factory = lambda ids: MapAssetResolver(paths=PATHS)
    return TestClient(app)


def _project(client: TestClient, timeline: dict | None = None) -> dict:
    response = client.post("/api/projects", json={
        "title": "剪辑测试", "timeline": timeline or _timeline()})
    assert response.status_code == 201, response.text
    return response.json()


def _post(client: TestClient, project_id: str, body: dict):
    return client.post(f"/api/projects/{project_id}/clips", json=body)


def _timeline_of(client: TestClient, project_id: str) -> dict:
    return client.get(f"/api/projects/{project_id}").json()["timeline"]


class Test写回剪辑:
    def test_删中间一段_成片变短(self, client):
        project = _project(client)

        response = _post(client, project["id"], {
            "version": project["version"], "clips": DELETED})
        assert response.status_code == 200, response.text
        body = response.json()

        assert body["duration_frames"] == 480
        assert body["clips"] == 2
        assert body["removed_ranges"] == [[300, 420]]
        assert body["removed_frames"] == 120
        timeline = _timeline_of(client, project["id"])
        assert timeline["duration_frames"] == 480
        assert timeline["base"]["clips"] == DELETED

    def test_超出新时长的空镜收回尾巴(self, client):
        project = _project(client)

        body = _post(client, project["id"], {
            "version": project["version"], "clips": DELETED}).json()

        timeline = _timeline_of(client, project["id"])
        assert timeline["brolls"][0]["end_frame"] == 480
        assert body["subtitle_lines"] >= 1

    def test_字幕默认不跟着删(self, client):
        project = _project(client, _timeline_without_tail_subtitle())

        body = _post(client, project["id"], {
            "version": project["version"], "clips": DELETED}).json()

        assert body["subtitle_dropped"] == 0
        assert body["subtitle_not_moved"] == 1
        assert "一起前移" in body["warnings"][0]

    def test_一起前移只动删除区后面的行(self, client):
        project = _project(client, _timeline_without_tail_subtitle())

        body = _post(client, project["id"], {
            "version": project["version"], "clips": DELETED,
            "subtitle_mode": "shift"}).json()

        assert body["subtitle_not_moved"] == 0
        lines = {line["id"]: line for line in
                 _timeline_of(client, project["id"])["subtitles"]["lines"]}
        assert lines["sub_00"]["start_frame"] == 0
        assert lines["sub_25"]["end_frame"] == 300
        assert (lines["sub_40"]["start_frame"], lines["sub_40"]["end_frame"]) == \
            (300, 350)

    def test_第二次请求回传删除区再前移(self, client):
        project = _project(client, _timeline_without_tail_subtitle())
        first = _post(client, project["id"], {
            "version": project["version"], "clips": DELETED}).json()

        second = _post(client, project["id"], {
            "version": first["version"], "clips": DELETED,
            "subtitle_mode": "shift",
            "removed_ranges": first["removed_ranges"]})

        assert second.status_code == 200, second.text
        assert second.json()["subtitle_not_moved"] == 0


class Test拦住坏参数:
    def test_留空档直接400(self, client):
        project = _project(client)

        response = _post(client, project["id"], {
            "version": project["version"],
            "clips": _clips((0, 300, 0, 300), (420, 600, 420, 600))})

        assert response.status_code == 400
        assert "磁吸开" in response.json()["detail"]

    def test_剪到源片外面422(self, client):
        project = _project(client)

        response = _post(client, project["id"], {
            "version": project["version"],
            "clips": _clips((0, 300, 0, 300), (300, 900, 420, 1020))})

        assert response.status_code == 422
        assert "源片一共只有" in response.json()["detail"]

    def test_版本对不上409(self, client):
        project = _project(client)

        response = _post(client, project["id"], {"version": 9, "clips": DELETED})

        assert response.status_code == 409

    def test_工程不存在404(self, client):
        response = _post(client, "prj_nope", {"version": 1, "clips": DELETED})

        assert response.status_code == 404


class Test老工程也能剪:
    def test_老工程没clips先补一条再改(self, client):
        """老工程 in_frame 不是 0 也不清零：新片段表的 source_in 从它接着算。"""
        timeline = _timeline()
        timeline["base"] = {"asset_id": "ast_base", "in_frame": 30, "out_frame": 630}
        project = _project(client, timeline)

        response = _post(client, project["id"], {
            "version": project["version"],
            "clips": _clips((0, 300, 30, 330), (300, 450, 480, 630))})

        assert response.status_code == 200, response.text
        saved = _timeline_of(client, project["id"])
        assert saved["base"]["in_frame"] == 30
        assert saved["base"]["clips"][1]["source_in"] == 480


def _timeline_without_tail_subtitle() -> dict:
    """去掉片尾那条字幕：让"后面没跟着动"的提示只剩一条，断言好写。"""
    timeline = _timeline()
    timeline["subtitles"]["lines"] = timeline["subtitles"]["lines"][:3]
    return timeline
