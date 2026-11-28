"""配镜/采纳接口的契约测试：不调模型、不花饯。"""

import threading
import time

from fastapi.testclient import TestClient

from server.api import create_app
from server.api import apply_support, routes_match
from server.domain.video.script import Caption, VideoScript
from server.infra.config import AppConfig
from server.infra.project.files import FileProjectRepository
from server.infra.video.plan_cache import file_hash
from server.infra.video.script_reader import save_scripts

PLAN = {"project": "", "total_frames": 0, "fps": 30.0, "total_sec": 0.0,
        "segments": [], "elapsed_sec": 0.0, "cached": False}

SEGMENT_PLAN = {**PLAN, "segments": [{
    "start_frame": 10, "end_frame": 30, "script": "", "scene": "", "strategy": "",
    "mode": "", "category": "", "category_short": "",
    "pieces": [{"asset_id": "m1", "filename": "m1.mp4", "category": "",
                "category_short": "", "start_frame": 10, "end_frame": 30,
                "src_in_frame": 0}]}]}

TIMELINE = {"schema_version": "2.0", "project_id": "", "fps": "30",
            "duration_frames": 30, "canvas": {"w": 1080, "h": 1920, "bg": "#000000"},
            "base": {"asset_id": "sample_v01"}, "brolls": [],
            "subtitles": {"enabled": False, "lines": []},
            "audio_tracks": [], "image_overlays": []}


def client_and_project(tmp_path, timeline=None):
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    repository = FileProjectRepository(config.projects_dir)
    record = repository.create("测试片子", timeline or TIMELINE)
    app = create_app(config, repository=repository)
    routes_match.run_match = lambda state, pid, progress, project="": PLAN
    return TestClient(app), record


def wait_job(client, job_id):
    for _ in range(100):
        state = client.get("/api/jobs/" + job_id).json()
        if state["status"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("任务没结束")


def submit_match(client, project_id) -> str:
    response = client.post("/api/projects/" + project_id + "/match")
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert wait_job(client, job_id)["status"] == "done"
    return job_id


def test_match返回任务_采纳能写时间轴(tmp_path):
    client, record = client_and_project(tmp_path)

    response = client.post("/api/projects/" + record.id + "/match")
    assert response.status_code == 202
    state = wait_job(client, response.json()["job_id"])
    assert state["status"] == "done"
    assert state["result"]["segments"] == []

    applied = client.post("/api/projects/" + record.id + "/apply-plan",
                          json={"version": record.version,
                                "job_id": response.json()["job_id"], "overrides": {}})
    assert applied.status_code == 200
    assert applied.json()["brolls"] == 0
    saved = client.get("/api/projects/" + record.id).json()
    assert saved["version"] == record.version + 1


def test_采纳不存在的任务给409(tmp_path):
    client, record = client_and_project(tmp_path)

    response = client.post("/api/projects/" + record.id + "/apply-plan",
                           json={"version": record.version,
                                 "job_id": "job_none", "overrides": {}})
    assert response.status_code == 409


def test_同一个工程重复提交复用同一个任务(tmp_path, monkeypatch):
    """关窗口再打开会再点一次分析：后台还在跑就返回原任务，不排队也不重复花钱。"""
    client, record = client_and_project(tmp_path)
    gate = threading.Event()

    def slow_match(state, project_id, progress, project=""):
        gate.wait(5)
        return PLAN

    monkeypatch.setattr(routes_match, "run_match", slow_match)
    try:
        first = client.post(f"/api/projects/{record.id}/match")
        assert first.status_code == 202
        second = client.post(f"/api/projects/{record.id}/match")
        assert second.status_code == 202
        assert second.json()["job_id"] == first.json()["job_id"]
    finally:
        gate.set()
    assert wait_job(client, first.json()["job_id"])["status"] == "done"


class TestSubtitleLookup:
    """新上传的片子字幕是空的：文案缓存的 key 带内容哈希，必须能对上。"""

    SOURCE_TIMELINE = {**TIMELINE, "base": {"asset_id": "src_001"}}

    def test_文案只有_asset加哈希_也能补字幕(self, tmp_path, monkeypatch):
        client, record = client_and_project(tmp_path, self.SOURCE_TIMELINE)
        library = tmp_path / "library"
        library.mkdir(exist_ok=True)   # create_app 建应用时已经建过
        (library / "src_001.mp4").write_bytes(b"source-video")
        (library / "m1.mp4").write_bytes(b"material")
        scripts = tmp_path / "video_scripts.json"
        digest = file_hash(library / "src_001.mp4")
        save_scripts(scripts, {f"src_001@{digest}": VideoScript(
            asset_id="src_001",
            captions=(Caption(10, 20, "第一句"), Caption(20, 30, "第二句")))})
        monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", scripts)
        monkeypatch.setattr(apply_support, "REUSE_HISTORY", tmp_path / "reuse.json")
        monkeypatch.setattr(routes_match, "run_match",
                            lambda state, pid, progress, project="": SEGMENT_PLAN)

        job_id = submit_match(client, record.id)
        applied = client.post(f"/api/projects/{record.id}/apply-plan",
                              json={"version": record.version, "job_id": job_id})

        assert applied.status_code == 200, applied.text
        assert applied.json()["subtitle_lines"] == 2
        assert applied.json()["warnings"] == []
        saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
        assert saved["subtitles"]["enabled"] is True
        assert [line["text"] for line in saved["subtitles"]["lines"]] == ["第一句", "第二句"]

    def test_精确_id_优先(self):
        exact = VideoScript(asset_id="a")
        scripts = {"a": exact, "a@hash": VideoScript(asset_id="a")}

        assert apply_support.script_for(scripts, "a", "hash") is exact

    def test_哈希命中优先于前缀兜底(self):
        fresh = VideoScript(asset_id="a")
        scripts = {"a@old": VideoScript(asset_id="a"), "a@new": fresh}

        assert apply_support.script_for(scripts, "a", "new") is fresh

    def test_内容对不上时用最新一条兜底(self):
        newest = VideoScript(asset_id="a")
        scripts = {"a@old1": VideoScript(asset_id="a"), "a@old2": newest}

        assert apply_support.script_for(scripts, "a", "换了文件") is newest

    def test_一条都没有就是_None(self):
        assert apply_support.script_for({"别的@x": VideoScript(asset_id="别的")},
                                        "a", "x") is None


class TestSkips:
    """保留原空镜：被点 X 的段不换，也不补字幕。"""

    def test_跳过第0段就不写_broll(self, tmp_path, monkeypatch):
        client, record = client_and_project(tmp_path)
        monkeypatch.setattr(routes_match, "run_match",
                            lambda state, pid, progress, project="": SEGMENT_PLAN)

        job_id = submit_match(client, record.id)
        applied = client.post(f"/api/projects/{record.id}/apply-plan",
                              json={"version": record.version, "job_id": job_id,
                                    "skips": [0]})

        assert applied.status_code == 200, applied.text
        assert applied.json()["brolls"] == 0
        saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
        assert saved["brolls"] == []

    def test_跳过段号越界给_422(self, tmp_path):
        client, record = client_and_project(tmp_path)
        job_id = submit_match(client, record.id)

        response = client.post(f"/api/projects/{record.id}/apply-plan",
                               json={"version": record.version, "job_id": job_id,
                                     "skips": [5]})

        assert response.status_code == 422
        assert "越界" in response.json()["detail"]


def plan_of(*pairs, asset="m1") -> dict:
    """每对 (start, end) 一段，pieces 就是这一段。"""
    segments = [{"start_frame": start, "end_frame": end, "script": "", "scene": "",
                 "strategy": "", "mode": "", "category": "", "category_short": "",
                 "pieces": [{"asset_id": asset, "filename": asset + ".mp4",
                             "category": "", "category_short": "",
                             "start_frame": start, "end_frame": end,
                             "src_in_frame": 0}]}
                for start, end in pairs]
    return {**PLAN, "segments": segments}


def timeline_with_lines(*rows) -> dict:
    lines = [{"id": f"se_{index}", "start_frame": start, "end_frame": end, "text": text}
             for index, (start, end, text) in enumerate(rows, start=1)]
    return {**TIMELINE, "subtitles": {"enabled": True, "lines": lines}}


def make_library(tmp_path, *asset_ids) -> None:
    library = tmp_path / "library"
    library.mkdir(exist_ok=True)
    for asset_id in asset_ids:
        (library / f"{asset_id}.mp4").write_bytes(b"video")


class TestKeepSubtitles:
    """单页编辑器换素材/保留原空镜时，用户改过的字幕不能被冲掉。"""

    def apply(self, client, record, monkeypatch, tmp_path, plan, **body):
        monkeypatch.setattr(routes_match, "run_match",
                            lambda state, pid, progress, project="": plan)
        monkeypatch.setattr(apply_support, "REUSE_HISTORY", tmp_path / "reuse.json")
        job_id = submit_match(client, record.id)
        version = client.get(f"/api/projects/{record.id}").json()["version"]
        return client.post(f"/api/projects/{record.id}/apply-plan",
                           json={"version": version, "job_id": job_id, **body})

    def test_换素材只动_broll_不动已有字幕(self, tmp_path, monkeypatch):
        client, record = client_and_project(tmp_path, timeline_with_lines(
            (10, 20, "这句手动改过"), (20, 30, "这句也是")))
        make_library(tmp_path, "m2")

        applied = self.apply(client, record, monkeypatch, tmp_path,
                             plan_of((10, 30), asset="m2"), subtitles_mode="keep")

        assert applied.status_code == 200, applied.text
        saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
        assert saved["brolls"][0]["asset"]["asset_id"] == "m2"
        assert saved["subtitles"]["enabled"] is True
        assert [row["text"] for row in saved["subtitles"]["lines"]] == ["这句手动改过", "这句也是"]

    def test_保留原空镜删掉这一段的字幕(self, tmp_path, monkeypatch):
        client, record = client_and_project(tmp_path, timeline_with_lines(
            (10, 20, "要删的"), (20, 30, "留着的")))
        make_library(tmp_path, "m1")

        applied = self.apply(client, record, monkeypatch, tmp_path,
                             plan_of((10, 20), (20, 30)), subtitles_mode="keep",
                             skips=[0])

        assert applied.status_code == 200, applied.text
        saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
        assert saved["brolls"][0]["start_frame"] == 20
        assert [row["text"] for row in saved["subtitles"]["lines"]] == ["留着的"]

    def test_没有字幕时自动生成一次(self, tmp_path, monkeypatch):
        client, record = client_and_project(tmp_path)
        make_library(tmp_path, "m1")
        scripts = tmp_path / "video_scripts.json"
        save_scripts(scripts, {"sample_v01": VideoScript(
            asset_id="sample_v01", captions=(Caption(10, 30, "首次自动生成"),))})
        monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", scripts)

        applied = self.apply(client, record, monkeypatch, tmp_path,
                             plan_of((10, 30)), subtitles_mode="keep")

        assert applied.status_code == 200, applied.text
        saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
        assert saved["subtitles"]["enabled"] is True
        assert [row["text"] for row in saved["subtitles"]["lines"]] == ["首次自动生成"]

    def test_默认_regenerate_覆盖已有字幕(self, tmp_path, monkeypatch):
        client, record = client_and_project(tmp_path, timeline_with_lines(
            (10, 20, "用户改过的")))
        make_library(tmp_path, "m1")
        scripts = tmp_path / "video_scripts.json"
        save_scripts(scripts, {"sample_v01": VideoScript(
            asset_id="sample_v01", captions=(Caption(10, 30, "重新生成的"),))})
        monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", scripts)

        applied = self.apply(client, record, monkeypatch, tmp_path, plan_of((10, 30)))

        assert applied.status_code == 200, applied.text
        saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
        assert [row["text"] for row in saved["subtitles"]["lines"]] == ["重新生成的"]

    def test_先跳过再恢复能补回该段字幕(self, tmp_path, monkeypatch):
        """跳过时字幕被删掉，恢复空镜后要补回来；已有行的区间不能重生成。"""
        client, record = client_and_project(tmp_path, timeline_with_lines(
            (10, 20, "第一句"), (20, 30, "第二句手动改")))
        make_library(tmp_path, "m1")
        scripts = tmp_path / "video_scripts.json"
        save_scripts(scripts, {"sample_v01": VideoScript(
            asset_id="sample_v01", captions=(Caption(10, 20, "脚本第一句"),
                                             Caption(20, 30, "脚本第二句")))})
        monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", scripts)
        plan = plan_of((10, 20), (20, 30))

        skipped = self.apply(client, record, monkeypatch, tmp_path, plan,
                             subtitles_mode="keep", skips=[0])
        assert skipped.status_code == 200, skipped.text
        after_skip = client.get(f"/api/projects/{record.id}").json()["timeline"]
        assert [row["text"] for row in after_skip["subtitles"]["lines"]] == ["第二句手动改"]

        restored = self.apply(client, record, monkeypatch, tmp_path, plan,
                              subtitles_mode="keep")
        assert restored.status_code == 200, restored.text
        saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
        lines = saved["subtitles"]["lines"]
        assert [row["text"] for row in lines] == ["脚本第一句", "第二句手动改"]
        # 保留下来的旧行沿用旧 id，只有补生成的那句发新号（审计 BUG-5）
        assert [row["id"] for row in lines] == ["se_3", "se_2"]
        assert saved["subtitles"]["enabled"] is True
