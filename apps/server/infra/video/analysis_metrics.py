"""配镜分析的阶段耗时指标：只记录，不改流程。

为什么要有它：线上日志只有 HTTP access，用户说"分析很慢"时看不出慢在哪。
这里在流水线各阶段打点，一条分析一行 JSONL 落到 `workspace/analysis_metrics.jsonl`，
同时把 timings/counts 塞进返回的 plan（日志和前端都能看）。

三条约束：
  · **不改业务行为**：只在这里记时间、记次数，不参与任何判断；
  · **不写密钥、不写大数组**：只记 id、帧数、条数和秒数，方便直接用 Excel/pandas 看；
  · **挂了不影响分析**：写指标文件失败（目录不可写等）就只当没记。

关闭开关：环境变量 `CUT_ANALYSIS_METRICS=0`。
"""

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

METRICS_NAME = "analysis_metrics.jsonl"
ENV_SWITCH = "CUT_ANALYSIS_METRICS"

#: 多线程会同时追加（检测/OCR/配镜分段都在不同线程），追加要串行。
_WRITE_LOCK = threading.Lock()


def enabled() -> bool:
    return os.environ.get(ENV_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")


class AnalysisTrace:
    """一条分析的打点器。线程安全：并发腿里的 lap/count 会从别的线程调进来。"""

    def __init__(self, state, project_id: str, kind: str = "match") -> None:
        self.kind = kind
        self.project_id = project_id
        self.asset_id = ""
        self.queue_wait_sec = _queue_wait(state, project_id)
        config = getattr(state, "config", None)
        self.workspace = Path(config.library_dir).parent if config else None
        self.started = time.monotonic()
        self.timings: dict[str, float] = {}
        self.counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def mark(self) -> float:
        """记一个起点，配合 lap 用。"""
        return time.monotonic()

    def lap(self, name: str, started: float) -> None:
        """从 started 到现在的耗时记进 name（同名累加）。"""
        self._add(name, time.monotonic() - started)

    @contextmanager
    def stage(self, name: str):
        """with 块就是一段耗时；异常也照记（失败的那段耗时同样有价值）。"""
        started = time.monotonic()
        try:
            yield
        finally:
            self._add(name, time.monotonic() - started)

    def timed(self, name: str, function):
        """给线程池/串行调用套一层计时，返回同签名函数。"""
        def wrapper(*args, **kwargs):
            started = time.monotonic()
            try:
                return function(*args, **kwargs)
            finally:
                self._add(name, time.monotonic() - started)
        return wrapper

    def counted(self, name: str, function):
        """给调用套一层计数，返回同签名函数。"""
        def wrapper(*args, **kwargs):
            self.count(name)
            return function(*args, **kwargs)
        return wrapper

    def count(self, name: str, value: int = 1) -> None:
        with self._lock:
            self.counts[name] = self.counts.get(name, 0) + int(value)

    def finish(self, plan: dict | None = None, cached: bool = False) -> dict:
        """收尾：写一行指标；plan 非空时把 timings/counts 也放进去（字段只增不改）。"""
        timings = {name: round(sec, 3) for name, sec in self.timings.items()}
        counts = dict(self.counts)
        record = {
            "at": _now(),
            "run_id": uuid.uuid4().hex[:12],
            "kind": self.kind,
            "project_id": self.project_id,
            "asset_id": self.asset_id,
            "queue_wait_sec": _round(self.queue_wait_sec),
            "total_sec": round(time.monotonic() - self.started, 3),
            "cached": bool(cached),
            "segments": len((plan or {}).get("segments") or []),
            "timings": timings,
            "counts": counts,
        }
        if plan is not None:
            plan["timings"] = timings
            plan["analysis_counts"] = counts
        _write(self.workspace, record)
        return record

    def _add(self, name: str, seconds: float) -> None:
        with self._lock:
            self.timings[name] = self.timings.get(name, 0.0) + max(0.0, seconds)


def _queue_wait(state, project_id: str) -> float | None:
    """任务创建到真正开始的时间。从 JobManager 里按工程找这条任务。"""
    jobs = getattr(state, "jobs", None)
    find = getattr(jobs, "find_running", None)
    if find is None:
        return None
    try:
        job = find("match", project_id=project_id)
    except (AttributeError, TypeError):
        return None
    created = float(getattr(job, "created_at", 0) or 0)
    return time.time() - created if created else None


def _write(workspace, record: dict) -> None:
    if workspace is None or not enabled():
        return
    try:
        with _WRITE_LOCK:
            target = Path(workspace) / METRICS_NAME
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a", encoding="utf-8") as file:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        # 指标只是观测：磁盘满/只读都不该让几分钟的分析白跑
        return


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 3)
