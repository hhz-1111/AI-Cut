"""分析任务队列：排队位次、同时最多 5 条、单线程串行。

前端只认 status='running'|'done'|'failed'，所以**排队中不新增状态**：
status 仍是 running，用 queue_position / message / queued_sec 区分。
"""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from server.api import create_app, routes_match
from server.infra.config import AppConfig
from server.infra.jobs import STATUS_DONE, STATUS_RUNNING, JobManager, TooManyJobsError
from server.infra.project import FileProjectRepository

PLAN = {"project": "", "total_frames": 0, "fps": 30.0, "total_sec": 0.0,
        "segments": [], "elapsed_sec": 0.0, "cached": False}

TIMELINE = {"schema_version": "2.0", "project_id": "", "fps": "30",
            "duration_frames": 30, "canvas": {"w": 1080, "h": 1920, "bg": "#000000"},
            "base": {"asset_id": "sample_v01"}, "brolls": [],
            "subtitles": {"enabled": False, "lines": []},
            "audio_tracks": [], "image_overlays": []}


def _get(manager: JobManager, job_id: str):
    job = manager.get(job_id)
    assert job is not None
    return job


def _wait_started(manager: JobManager, job_id: str, timeout: float = 5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = _get(manager, job_id)
        if job.started_at:
            return job
        time.sleep(0.01)
    raise AssertionError("任务一直没开始")


def _wait_done(manager: JobManager, job_id: str, timeout: float = 10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = _get(manager, job_id)
        if job.status != STATUS_RUNNING:
            return job
        time.sleep(0.01)
    raise AssertionError("任务超时没结束")


def _blocker():
    gate = threading.Event()

    def target(progress):
        gate.wait(10)
        return {}

    return gate, target


class TestQueuePosition:
    def test_排队中仍是_running_带位次和提示(self):
        manager = JobManager(max_workers=1)
        gate, target = _blocker()
        first = manager.submit("match", target)
        _wait_started(manager, first.id)
        second = manager.submit("match", target)
        third = manager.submit("match", target)
        try:
            waiting = _get(manager, second.id)
            assert waiting.status == STATUS_RUNNING      # 不新增 queued 状态
            assert waiting.queue_position == 1
            assert waiting.message == "排队中（前面还有 1 条）"
            assert waiting.queued_sec > 0
            assert _get(manager, third.id).queue_position == 2
        finally:
            gate.set()
        for job in (first, second, third):
            assert _wait_done(manager, job.id).status == STATUS_DONE
        assert _get(manager, second.id).queue_position == 0

    def test_单线程串行_第二个等第一个结束(self):
        manager = JobManager(max_workers=1)
        gate = threading.Event()
        order: list[str] = []

        def first_target(progress):
            gate.wait(10)
            order.append("first")
            return {}

        def second_target(progress):
            order.append("second")
            return {}

        first = manager.submit("match", first_target)
        _wait_started(manager, first.id)
        second = manager.submit("match", second_target)
        assert second.started_at == 0        # 还没轮到它
        gate.set()
        _wait_done(manager, first.id)
        _wait_done(manager, second.id)

        assert order == ["first", "second"]
        assert second.started_at >= first.started_at


class TestLimit:
    def test_超过未完成上限给中文错误(self):
        manager = JobManager(max_workers=1)
        gate, target = _blocker()
        jobs = [manager.submit_unique("match", target, meta={"project_id": f"p{index}"},
                                      max_unfinished=2) for index in range(2)]
        try:
            with pytest.raises(TooManyJobsError) as err:
                manager.submit_unique("match", target, meta={"project_id": "p3"},
                                      max_unfinished=2)
            assert "最多同时 2 条" in str(err.value)
            # 同一个工程重复提交是复用，不该被上限挡住
            assert manager.submit_unique("match", target, meta={"project_id": "p0"},
                                         max_unfinished=2).id == jobs[0].id
        finally:
            gate.set()
        for job in jobs:
            _wait_done(manager, job.id)

    def test_任务结束后腾出名额(self):
        manager = JobManager(max_workers=1)
        first = manager.submit_unique("match", lambda progress: {}, meta={"project_id": "p0"},
                                      max_unfinished=1)
        _wait_done(manager, first.id)

        second = manager.submit_unique("match", lambda progress: {}, meta={"project_id": "p1"},
                                       max_unfinished=1)

        assert _wait_done(manager, second.id).status == STATUS_DONE


def _client_with_projects(tmp_path, count: int = 6):
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    repository = FileProjectRepository(config.projects_dir)
    project_ids = [repository.create(f"片子{index}", TIMELINE).id
                   for index in range(count)]
    return TestClient(create_app(config, repository=repository)), project_ids


class TestMatchRoute:
    def test_同时最多_5_条分析_第_6_条给_429(self, tmp_path, monkeypatch):
        client, project_ids = _client_with_projects(tmp_path)
        gate = threading.Event()

        def slow_match(state, project_id, progress, project=""):
            gate.wait(10)
            return PLAN

        monkeypatch.setattr(routes_match, "run_match", slow_match)
        accepted = []
        try:
            for project_id in project_ids[:5]:
                response = client.post(f"/api/projects/{project_id}/match")
                assert response.status_code == 202
                accepted.append(response.json()["job_id"])
            rejected = client.post(f"/api/projects/{project_ids[5]}/match")
            assert rejected.status_code == 429
            assert "最多同时 5 条" in rejected.json()["detail"]
            # 排队中的任务：status 仍 running，带位次/提示
            waiting = next(client.get(f"/api/jobs/{job_id}").json()
                           for job_id in accepted
                           if client.get(f"/api/jobs/{job_id}").json()["queue_position"] > 0)
            assert waiting["status"] == "running"
            assert waiting["message"].startswith("排队中")
            assert waiting["queued_sec"] >= 0
        finally:
            gate.set()
        for job_id in accepted:
            _wait_route_job(client, job_id)


def _wait_route_job(client: TestClient, job_id: str, timeout: float = 10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = client.get(f"/api/jobs/{job_id}").json()
        if state["status"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("任务超时没结束")
