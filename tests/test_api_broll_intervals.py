"""broll-intervals 接口契约：人工编辑后的任意空镜区间写回时间轴。

不调模型、不花饯。素材库是真文件夹（扫描靠路径，帧数用假 probe 给），
所以能覆盖"素材不存在 / 跨项目 / 不是空镜 / 循环超限"这些该 422 的情况。
"""

from pathlib import Path

from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.render.assets import MediaDetails
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig
from server.infra.project.files import FileProjectRepository

FPS = 30
DURATION = 300
PILATES = "普拉提"
YOGA = "瑜伽"

CATALOG = ProjectCatalog.from_dict({"projects": [
    {"id": PILATES, "teacher": "示例老师甲",
     "categories": {"利益点": {"short": "利益点"}, "痛点": {"short": "痛点"}}},
    {"id": YOGA, "teacher": "小鱼", "categories": {"痛点": {"short": "痛点"}}},
]})


class FakeProbe:
    """按文件名给帧数；没登记的默认 300 帧（够铺 10 秒）。"""

    def __init__(self, frames: dict[str, int] | None = None) -> None:
        self.frames = frames or {}

    def details_of(self, path):
        name = Path(path).stem
        return MediaDetails(width=720, height=1280,
                            frame_count=self.frames.get(name, 300),
                            has_audio=False, has_video=True, fps="30")


def old_broll(start: int, end: int, project: str = PILATES) -> dict:
    """改之前时间轴里的一条 broll。

    它有两个作用：认出这条片子属于哪个项目；以及当 regenerate_changed 的"旧区间"。
    """
    return {"id": f"br_old_{start}", "start_frame": start, "end_frame": end,
            "status": "suggested",
            "asset": {"asset_id": f"{project}/利益点/m1", "src_in_frame": 0},
            "fit": {"mode": "cover_crop"},
            "semantics": {"project": project, "category": "利益点",
                          "category_short": "利益点", "segment_index": 0}}


def timeline_with(brolls=None, lines=None, duration: int = DURATION) -> dict:
    return {
        "schema_version": "2.0", "project_id": "", "fps": "30",
        "duration_frames": duration,
        "canvas": {"w": 720, "h": 1280, "bg": "#000000"},
        "base": {"asset_id": "sample_v01"},
        "brolls": brolls or [],
        "subtitles": {"enabled": bool(lines), "lines": lines or []},
        "audio_tracks": [], "image_overlays": [],
    }


def subtitle_line(start: int, end: int, text: str) -> dict:
    return {"id": f"se_{start}", "start_frame": start, "end_frame": end, "text": text}


def write_materials(library, *asset_ids: str) -> None:
    """按 asset_id（相对路径去后缀）建文件；内容无所谓，帧数由 FakeProbe 给。"""
    for asset_id in asset_ids:
        target = library / f"{asset_id}.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"video:{asset_id}".encode())


def app_of(tmp_path, timeline: dict, frames: dict[str, int] | None = None):
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output", projects=CATALOG)
    repository = FileProjectRepository(config.projects_dir)
    record = repository.create("区间编辑", timeline)
    app = create_app(config, repository=repository)
    app.state.probe = FakeProbe(frames)
    return TestClient(app), record


def interval(start: int, end: int, asset: str, category: str = "利益点",
             origin: str = "ai") -> dict:
    return {"start_frame": start, "end_frame": end, "asset_id": asset,
            "category": category, "category_short": category, "origin": origin}


def post_intervals(client, record, intervals, *, mode="keep", version=None):
    return client.post(
        f"/api/projects/{record.id}/broll-intervals",
        json={"version": record.version if version is None else version,
              "intervals": intervals, "subtitles_mode": mode})


def saved_timeline(client, record) -> dict:
    return client.get(f"/api/projects/{record.id}").json()["timeline"]


class TestWriteIntervals:
    def test_正常写回两条区间(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))
        write_materials(tmp_path / "library", "普拉提/利益点/m1")

        response = post_intervals(client, record, [
            interval(30, 60, "普拉提/利益点/m1"),
            interval(60, 90, "普拉提/利益点/m1")])

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["brolls"] == 2
        assert body["version"] == record.version + 1
        saved = saved_timeline(client, record)
        assert [(row["start_frame"], row["end_frame"]) for row in saved["brolls"]] == [
            (30, 60), (60, 90)]
        assert [row["id"] for row in saved["brolls"]] == ["br_manual_1", "br_manual_2"]
        assert saved["brolls"][0]["fit"] == {"mode": "cover_crop"}
        assert saved["brolls"][0]["asset"] == {"asset_id": "普拉提/利益点/m1",
                                              "src_in_frame": 0}
        assert saved["brolls"][0]["semantics"] == {
            "project": PILATES, "category": "利益点",
            "category_short": "利益点", "origin": "ai"}

    def test_空区间表示全部恢复原片(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with(
            [old_broll(30, 60)], lines=[subtitle_line(30, 60, "原来有字幕")]))

        response = post_intervals(client, record, [])

        assert response.status_code == 200, response.text
        saved = saved_timeline(client, record)
        assert saved["brolls"] == []
        assert saved["subtitles"] == {"enabled": False, "lines": []}

    def test_origin_缺省写_manual(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))
        write_materials(tmp_path / "library", "普拉提/利益点/m1")

        response = post_intervals(client, record, [
            {"start_frame": 30, "end_frame": 60, "asset_id": "普拉提/利益点/m1"}])

        assert response.status_code == 200, response.text
        assert saved_timeline(client, record)["brolls"][0]["semantics"]["origin"] == "manual"

    def test_工程不存在给_404(self, tmp_path):
        client, _record = app_of(tmp_path, timeline_with())

        response = client.post("/api/projects/prj_000000000000/broll-intervals",
                               json={"version": 1, "intervals": []})

        assert response.status_code == 404


class TestValidation:
    def test_没排序给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))

        response = post_intervals(client, record, [
            interval(60, 90, "普拉提/利益点/m1"), interval(30, 60, "普拉提/利益点/m1")])

        assert response.status_code == 422
        assert "排序" in response.json()["detail"]

    def test_重叠给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))

        response = post_intervals(client, record, [
            interval(30, 90, "普拉提/利益点/m1"),
            interval(60, 120, "普拉提/利益点/m1")])

        assert response.status_code == 422
        assert "压在一起" in response.json()["detail"]

    def test_超出片长给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))

        response = post_intervals(client, record, [
            interval(30, DURATION + 1, "普拉提/利益点/m1")])

        assert response.status_code == 422
        assert "超出" in response.json()["detail"]

    def test_太短给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))

        response = post_intervals(client, record, [interval(30, 35, "普拉提/利益点/m1")])

        assert response.status_code == 422
        assert "太短" in response.json()["detail"]

    def test_起止反过来给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))

        response = post_intervals(client, record, [interval(60, 30, "普拉提/利益点/m1")])

        assert response.status_code == 422
        assert "起止不对" in response.json()["detail"]


class TestMaterials:
    def test_素材不存在给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))

        response = post_intervals(client, record, [
            interval(30, 60, "普拉提/利益点/没这条")])

        assert response.status_code == 422
        assert "素材库里没有" in response.json()["detail"]

    def test_跨项目素材给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))
        write_materials(tmp_path / "library", "瑜伽/痛点/m2")

        response = post_intervals(client, record, [interval(30, 60, "瑜伽/痛点/m2")])

        assert response.status_code == 422
        assert "项目" in response.json()["detail"]

    def test_不是空镜分类给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))
        write_materials(tmp_path / "library", "普拉提/其他/m3")

        response = post_intervals(client, record, [interval(30, 60, "普拉提/其他/m3")])

        assert response.status_code == 422
        assert "不是空镜" in response.json()["detail"]

    def test_循环次数超限给_422(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]),
                                frames={"短素材": 10})
        write_materials(tmp_path / "library", "普拉提/利益点/短素材")

        response = post_intervals(client, record, [
            interval(30, 130, "普拉提/利益点/短素材")])

        assert response.status_code == 422
        assert "循环" in response.json()["detail"]

    def test_没有区间就不查素材(self, tmp_path):
        client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))

        response = post_intervals(client, record, [])

        assert response.status_code == 200
        assert response.json()["brolls"] == 0
