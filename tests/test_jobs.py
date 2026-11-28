"""后台任务：提交、进度、成功/失败结果。"""

import threading
import time

from server.infra.jobs import STATUS_DONE, STATUS_FAILED, JobManager


def wait(job_manager, job_id, timeout: float = 5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = job_manager.get(job_id)
        if job is not None and job.status != "running":
            return job
        time.sleep(0.01)
    raise AssertionError("任务超时没结束")


def test_提交任务_进度和结果都能查到():
    manager = JobManager(max_workers=1)

    def target(progress):
        progress(40, "干到四成")
        progress(90, "快好了")
        return {"ok": True}

    job = manager.submit("test", target)
    done = wait(manager, job.id)

    assert done.status == STATUS_DONE
    assert done.progress == 100
    assert done.result == {"ok": True}


def test_任务报错_错误消息留在job上():
    manager = JobManager(max_workers=1)

    def target(progress):
        raise RuntimeError("素材库没有画像")

    job = manager.submit("test", target)
    failed = wait(manager, job.id)

    assert failed.status == STATUS_FAILED
    assert "素材库没有画像" in failed.error
    assert "素材库没有画像" in failed.message


def test_不存在的任务返回空():
    assert JobManager(max_workers=1).get("job_没有") is None


def test_进度只增不减_晚到的低数值不会让进度条回退():
    manager = JobManager(max_workers=1)
    reached = threading.Event()
    release = threading.Event()
    reverted = threading.Event()
    hold = threading.Event()

    def target(progress):
        progress(40, "四成")
        reached.set()
        release.wait(2)
        progress(10, "检测那边晚到的低进度")
        reverted.set()
        hold.wait(2)
        return {}

    job = manager.submit("test", target)
    assert reached.wait(2)
    try:
        assert job.progress == 40
        release.set()
        assert reverted.wait(2)
        # 只有 10 真的写回去了，这条断言才有意义；100 是任务收尾才写
        assert job.progress == 40
    finally:
        release.set()
        hold.set()
    assert wait(manager, job.id).progress == 100


def test_同一工程已经在跑就复用它():
    manager = JobManager(max_workers=1)
    gate = threading.Event()

    def target(progress):
        gate.wait(2)
        return {}

    job = manager.submit("match", target, meta={"project_id": "p1"})
    try:
        assert manager.find_running("match", project_id="p1") is job
        assert manager.find_running("match", project_id="p2") is None
        assert manager.find_running("render", project_id="p1") is None
    finally:
        gate.set()
    wait(manager, job.id)
    assert manager.find_running("match", project_id="p1") is None


def test_并发重复提交也只排一个任务():
    manager = JobManager(max_workers=1)
    gate = threading.Event()

    def target(progress):
        gate.wait(2)
        return {}

    first = manager.submit_unique("match", target, meta={"project_id": "p1"})
    second = manager.submit_unique("match", target, meta={"project_id": "p1"})
    try:
        assert second is first
    finally:
        gate.set()
    wait(manager, first.id)
