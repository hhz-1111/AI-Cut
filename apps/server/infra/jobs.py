"""进程内后台任务：提交 → 查进度 → 取结果。

配镜要几分钟，不能一直占着 HTTP 请求。现在只有一个本地用户，用线程池就够了；
将来多用户/多机再换 Redis 或进程池，接口（submit/get）不用改。

任务只在内存里，进程重启就没了 —— 配镜结果本身有整条计划缓存兜底，
重启后重跑一次也能命中。

**排队位次**（2026-11-19）：单工作线程下，没轮到的任务状态仍是 `running`
（前端只认 running/done/failed，别新增第四种状态），但会带上
`queue_position`（前面还有几条没完成）和 `message`（"排队中（前面还有 N 条）"）。
`queued_sec` 是排队等了多久；开始执行后冻结，用于分析指标。
"""

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"


class TooManyJobsError(RuntimeError):
    """同类任务排队已满。消息直接给人看（接口会翻成 429）。"""


@dataclass
class Job:
    """一个后台任务。progress 是 0~100，message 是给人看的一句话。"""

    id: str
    kind: str
    status: str = STATUS_RUNNING
    progress: int = 0
    message: str = ""
    result: dict | None = None
    error: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    #: 真正开始执行的时间。0 = 还在排队（status 仍是 running）
    started_at: float = 0.0
    #: 排队位次：0 = 正在跑/已结束；>=1 = 前面还有几条没完成
    queue_position: int = 0
    #: 排队等了多少秒；开始执行后冻结
    queued_sec: float = 0.0
    #: 提交时带的上下文（比如 project_id）。任务本身不关心，接口校验用。
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "job_id": self.id,
            "kind": self.kind,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "error": self.error,
            "result": self.result,
            "meta": self.meta,
            "queue_position": self.queue_position,
            "queued_sec": round(self.queued_sec, 2),
        }


class JobManager:
    """单工作线程的任务队列。配镜/渲染都是重活，并行跑只会互相拖慢。"""

    def __init__(self, max_workers: int = 1) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers,
                                            thread_name_prefix="cut-job")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def submit(self, kind: str, target, meta: dict | None = None) -> Job:
        """target(progress) 在后台跑；progress(percent, message) 更新进度。"""
        return self._enqueue(kind, target, dict(meta or {}))

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                self._refresh_locked(job)
            return job

    def find_running(self, kind: str, **meta) -> Job | None:
        """同一件事已经在跑（含排队）就复用它，不再排第二个。"""
        with self._lock:
            return self._running_locked(kind, meta)

    def submit_unique(self, kind: str, target, meta: dict | None = None,
                      max_unfinished: int | None = None) -> Job:
        """同一件事已经在跑就复用；没有就排一个。

        查重、上限检查、建任务在同一把锁里，两个请求同时到也只排一个。
        max_unfinished 是"同类未完成任务（运行中+排队）最多几条"，超了抛
        TooManyJobsError（配镜用：用户要求最多同时 5 条分析）。
        """
        meta = dict(meta or {})
        with self._lock:
            running = self._running_locked(kind, meta)
            if running is not None:
                # 复用时也刷新一下排队位次/提示，POST 响应里的位次才是当前值
                self._refresh_locked(running)
                return running
            if max_unfinished is not None:
                unfinished = self._unfinished_locked(kind)
                if unfinished >= max_unfinished:
                    raise TooManyJobsError(
                        f"最多同时 {max_unfinished} 条分析任务（现在有 {unfinished} 条"
                        f"在排队/运行），等前面几条跑完再上传")
            job = Job(id=f"job_{uuid.uuid4().hex[:12]}", kind=kind, meta=meta)
            self._jobs[job.id] = job
            self._refresh_locked(job)
        self._executor.submit(self._run, job.id, target)
        return job

    def _enqueue(self, kind: str, target, meta: dict) -> Job:
        job = Job(id=f"job_{uuid.uuid4().hex[:12]}", kind=kind, meta=meta)
        with self._lock:
            self._jobs[job.id] = job
            self._refresh_locked(job)
        self._executor.submit(self._run, job.id, target)
        return job

    def _running_locked(self, kind: str, meta: dict) -> Job | None:
        for job in self._jobs.values():
            if job.status != STATUS_RUNNING or job.kind != kind:
                continue
            if all(job.meta.get(key) == value for key, value in meta.items()):
                return job
        return None

    def _unfinished_locked(self, kind: str) -> int:
        """同类还没结束的任务数（运行中 + 还在排队，都是 status=running）。"""
        return sum(1 for job in self._jobs.values()
                   if job.kind == kind and job.status == STATUS_RUNNING)

    def _refresh_locked(self, job: Job) -> None:
        """刷新排队位次/等待时长/提示语。正在跑或已结束的位次归 0。"""
        if job.status != STATUS_RUNNING or job.started_at:
            job.queue_position = 0
            return
        ahead = 0
        for other in self._jobs.values():
            if other.id == job.id:
                break
            if other.status == STATUS_RUNNING:
                ahead += 1
        job.queue_position = ahead
        job.queued_sec = time.time() - job.created_at
        job.message = (f"排队中（前面还有 {ahead} 条）" if ahead
                       else "排队中（马上开始）")

    def _run(self, job_id: str, target) -> None:
        self._mark_started(job_id)

        def progress(percent: int, message: str = "") -> None:
            self._update(job_id, progress=max(0, min(100, int(percent))),
                         message=message)

        try:
            result = target(progress)
        except Exception as exc:  # noqa: BLE001 —— 后台任务的错必须落到 job 上给人看
            self._update(job_id, status=STATUS_FAILED, error=str(exc),
                         message=f"失败：{exc}")
            return

        self._update(job_id, status=STATUS_DONE, progress=100,
                     message="完成", result=result)

    def _mark_started(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.started_at = time.time()
            job.queued_sec = job.started_at - job.created_at
            job.queue_position = 0
            job.message = ""

    def _update(self, job_id: str, **changes) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            # 进度只能往前走：检测/读字幕并行跑时各自报进度，晚到的低数值会让进度条回退
            if "progress" in changes:
                changes["progress"] = max(job.progress, int(changes["progress"]))
            for key, value in changes.items():
                setattr(job, key, value)
            job.updated_at = time.time()
