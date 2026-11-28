"""数字人任务存储：任务落盘 + 生成队列。

为什么不用 `infra/jobs.py`：那边是纯内存单线程，进程重启就丢 `hifly_task_id`
（飞影那边生成完了没人认领），几分钟的轮询还会把配镜/渲染堵死。
这里只管"存什么"：**不调用飞影/Fish，也不做路由**。

目录结构：
    <root>/index.json             任务列表 + active_task_id（当前生成中的任务）
    <root>/<task_id>/task.json    单个任务；音频/视频以后放同一目录

所有写盘都走 `project/json_io` 的原子写；读坏文件报中文错误，不存在回空。
`active_task_id` 仍只允许一个——真正提交飞影的任务同一时刻一条；
其余任务 status=queued 排队，最多 10 条。进程内锁 + 落盘 active_task_id：
单个 uvicorn 进程够用，以后多进程/多机要换成文件锁或数据库（改这一个文件即可）。
"""

import copy
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..project.json_io import read_json_or, write_json_atomic

INDEX_NAME = "index.json"
TASK_NAME = "task.json"

#: 同时最多排队多少条（不含正在生成的那条）。
MAX_QUEUE = 10
STATUS_QUEUED = "queued"

MODES = ("text", "audio", "import")
VOICE_SOURCES = ("hifly", "fish")

#: 任务字段的默认值。路由/前端按这套字段读写；以后多加字段在 create/update
#: 里当 `**fields` 传进来就行（存储不拦未知字段，方便前后端一起加字段）。
TASK_DEFAULTS = {
    "id": "",
    "title": "",
    "mode": "text",
    "status": "draft",
    #: 排队位次（0=正在生成/没排队；>=1=前面还有几条）。
    "queue_position": 0,
    "avatar_id": "",
    "avatar_title": "",
    "voice_source": "hifly",
    "hifly_voice_id": "",
    "hifly_voice_title": "",
    "fish_voice_id": "",
    "fish_voice_title": "",
    "fish_voice_state": "available",
    "text": "",
    "audio_path": "",
    "audio_status": "none",
    "audio_params": {},
    "audio_original_path": "",
    "breath_status": "none",
    "breath_mode": "normal",
    "breath_analysis_path": "",
    "breath_original_sec": 0,
    "breath_processed_sec": 0,
    "breath_saved_sec": 0,
    "breath_cut_count": 0,
    "breath_audio_hash": "",
    "breath_applied_at": "",
    "broll_status": "none",
    "broll_project": "",
    "broll_project_name": "",
    "broll_plan_path": "",
    "broll_original_sec": 0,
    "broll_sec": 0,
    "broll_face_ratio": 0,
    "broll_broll_ratio": 0,
    "broll_segment_count": 0,
    "broll_generated_at": "",
    "broll_project_id": "",
    "hifly_task_id": "",
    "video_path": "",
    "error": "",
    "created_at": "",
    "updated_at": "",
}

#: 由存储自己管、调用方不能手填的字段。
MANAGED_FIELDS = ("id", "created_at", "updated_at")

TASK_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")

#: 读文件时区分"文件不在"和"文件坏了"用的哨兵。
_MISSING = object()
_BROKEN = object()


class TaskStoreError(ValueError):
    """任务存储出错（参数不对 / 文件读不出来）。消息直接给人看。"""


class TaskNotFoundError(TaskStoreError):
    """没有这条数字人任务。"""


class TaskBusyError(TaskStoreError):
    """已有任务在生成。同一时刻只准一条（单飞）。"""


class TaskQueueFullError(TaskStoreError):
    """排队队列已满（最多 10 条）。"""


class DigitalHumanTaskStore:
    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._index_path = self._root / INDEX_NAME
        self._lock = threading.Lock()

    # ---------- 读 ----------

    def list_tasks(self) -> list[dict]:
        """任务列表，新创建的在前。没有任务回空列表。"""
        with self._lock:
            return copy.deepcopy(self._load_index()["tasks"])

    def get(self, task_id: str) -> dict | None:
        """单任务；找不到回 None。

        先读任务自己的 task.json（最全、最新），文件不在再回退索引里那一份。
        索引坏了不影响单任务读取 —— 列表接口会报错，用户还能看到/下载已有任务。
        """
        task_id = str(task_id or "")
        if not _valid_id(task_id):
            return None
        with self._lock:
            task = self._read_task(task_id)
            if task is not None:
                return task
            return _find(self._load_index()["tasks"], task_id)

    # ---------- 写 ----------

    def create(self, title: str, mode: str, **fields) -> dict:
        """新建任务，返回完整记录（含生成的 id 和时间）。"""
        _validate_fields(fields)
        _check_choice("mode", mode, MODES)
        task = _new_task(title, mode, fields)
        with self._lock:
            index = self._load_index()
            self._write_task(task)
            index["tasks"].insert(0, task)
            self._write_index(index)
        return copy.deepcopy(task)

    def update(self, task_id: str, **fields) -> dict:
        """改字段并刷新 updated_at；任务不存在抛 TaskNotFoundError。"""
        _validate_fields(fields)
        with self._lock:
            index = self._load_index()
            task = self._require_task(index, task_id)
            task.update(copy.deepcopy(fields))
            task["updated_at"] = _now()
            self._write_task(task)
            _replace(index["tasks"], task)
            self._write_index(index)
        return copy.deepcopy(task)

    def delete(self, task_id: str) -> bool:
        """删任务：索引、单飞锁、整个任务目录（音频/视频）一起清掉。"""
        task_id = str(task_id or "")
        if not _valid_id(task_id):
            return False
        with self._lock:
            index = self._load_index()
            folder = self._root / task_id
            kept = [row for row in index["tasks"] if str(row.get("id")) != task_id]
            removed_from_index = len(kept) != len(index["tasks"])
            if not removed_from_index and not folder.is_dir():
                return False
            index["tasks"] = kept
            if index["active_task_id"] == task_id:
                index["active_task_id"] = None
            self._write_index(index)
            shutil.rmtree(folder, ignore_errors=True)
        return True

    # ---------- 单飞锁 ----------

    def active_task_id(self) -> str | None:
        with self._lock:
            return self._load_index()["active_task_id"]

    def set_active(self, task_id: str | None) -> None:
        """直接指定/清空在生成的任务（删任务、启动自检用）。"""
        with self._lock:
            index = self._load_index()
            if task_id is None:
                index["active_task_id"] = None
            else:
                self._require_task(index, str(task_id))
                index["active_task_id"] = str(task_id)
            self._write_index(index)

    def queue_generation(self, task_id: str) -> tuple[str, int]:
        """把任务放进生成队列，返回 `(状态, 排队位次)`。

        状态：
          · "generating"：当前没有任务在生成，这条马上可以由调用方提交飞影；
          · "queued"：前面已有任务在生成，这条排队（位次从 1 开始）。
        同一个任务重复调用是幂等的，不会重复排队。
        """
        task_id = str(task_id or "")
        with self._lock:
            index = self._load_index()
            task = self._require_task(index, task_id)
            active = index["active_task_id"]
            if active == task_id:
                return ("generating", 0)
            if task.get("status") == STATUS_QUEUED:
                return ("queued", self._queue_position(index, task_id))
            queued = _queued(index["tasks"])
            if active is None:
                index["active_task_id"] = task_id
                task["status"] = "generating"
                task["queue_position"] = 0
                self._write_task(task)
                _replace(index["tasks"], task)
                self._write_index(index)
                return ("generating", 0)
            if len(queued) >= MAX_QUEUE:
                raise TaskQueueFullError(
                    f"最多同时排队 {MAX_QUEUE} 条数字人任务，等前面几条完成再提交")
            task["status"] = STATUS_QUEUED
            task["queue_position"] = len(queued) + 1
            self._write_task(task)
            _replace(index["tasks"], task)
            self._write_index(index)
            return ("queued", len(queued) + 1)

    def next_queued(self) -> dict | None:
        """没有正在生成的任务时，取排队最久的一条并占住生成位。"""
        with self._lock:
            index = self._load_index()
            if index["active_task_id"]:
                return None
            queued = _queued(index["tasks"])
            if not queued:
                return None
            queued.sort(key=lambda row: (str(row.get("created_at") or ""),
                                         str(row.get("id") or "")))
            task = queued[0]
            index["active_task_id"] = str(task["id"])
            task["status"] = "generating"
            task["queue_position"] = 0
            self._write_task(task)
            _replace(index["tasks"], task)
            self._write_index(index)
            return copy.deepcopy(task)

    def queued_count(self) -> int:
        with self._lock:
            return len(_queued(self._load_index()["tasks"]))

    def release_generation(self, task_id: str) -> bool:
        """释放生成位。不是当前占用的那条就什么都不做（返回 False）。"""
        task_id = str(task_id or "")
        with self._lock:
            index = self._load_index()
            if index["active_task_id"] != task_id:
                return False
            index["active_task_id"] = None
            self._write_index(index)
            return True

    def _queue_position(self, index: dict, task_id: str) -> int:
        queued = _queued(index["tasks"])
        queued.sort(key=lambda row: (str(row.get("created_at") or ""),
                                     str(row.get("id") or "")))
        for position, row in enumerate(queued, start=1):
            if str(row.get("id")) == task_id:
                return position
        return 0

    # ---------- 文件 ----------

    def _load_index(self) -> dict:
        data = _read_json(self._index_path, f"数字人任务索引 {INDEX_NAME}", _MISSING)
        if data is _MISSING:
            return {"active_task_id": None, "tasks": []}
        return _index_rows(data)

    def _write_index(self, index: dict) -> None:
        write_json_atomic(self._index_path, {
            "active_task_id": index["active_task_id"],
            "tasks": index["tasks"],
        })

    def _read_task(self, task_id: str) -> dict | None:
        path = self._root / task_id / TASK_NAME
        data = _read_json(path, f"数字人任务 {task_id} 的 {TASK_NAME}", _MISSING)
        if data is _MISSING:
            return None
        if not isinstance(data, dict):
            raise TaskStoreError(
                f"数字人任务 {task_id} 的 {TASK_NAME} 格式不对：应该是一个对象")
        return _normalise(task_id, data)

    def _write_task(self, task: dict) -> None:
        folder = self._root / task["id"]
        folder.mkdir(parents=True, exist_ok=True)
        write_json_atomic(folder / TASK_NAME, task)

    def _require_task(self, index: dict, task_id: str) -> dict:
        if not _valid_id(task_id):
            raise TaskNotFoundError(f"没有这条数字人任务：{task_id or '（空 id）'}")
        task = self._read_task(task_id)
        if task is not None:
            return task
        found = _find(index["tasks"], task_id)
        if found is None:
            raise TaskNotFoundError(f"没有这条数字人任务：{task_id}")
        return found


# ---------- 纯函数 ----------

def _now() -> str:
    """UTC ISO 字符串。别用本地时区，换台机器时间就对不上。"""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _valid_id(task_id: str) -> bool:
    """id 会拼进目录路径，必须掐死字符集。"""
    return bool(TASK_ID_PATTERN.match(str(task_id or "")))


def _read_json(path: Path, label: str, default):
    """文件不在给 default；文件在但读不出来就报中文错误。

    `read_json_or` 会把"坏文件"静默吞成默认值 —— 任务记录不能这么干：
    index.json 坏了要明确告诉用户，否则任务列表会凭空清空。
    """
    if not path.is_file():
        return default
    data = read_json_or(path, _BROKEN)
    if data is _BROKEN:
        raise TaskStoreError(
            f"{label} 读不出来：{path} 内容不是合法的 JSON（或者文件读不了）。"
            f"删掉这个文件可以重建，别的任务记录不会丢"
        )
    return data


def _index_rows(data) -> dict:
    if not isinstance(data, dict):
        raise TaskStoreError(f"数字人任务索引 {INDEX_NAME} 格式不对：应该是一个对象")
    rows = data.get("tasks", [])
    active = data.get("active_task_id")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise TaskStoreError(
            f"数字人任务索引 {INDEX_NAME} 格式不对：tasks 应该是任务对象列表")
    if active is not None and not isinstance(active, str):
        raise TaskStoreError(
            f"数字人任务索引 {INDEX_NAME} 格式不对：active_task_id 应该是任务 id 或 null")
    return {"active_task_id": active, "tasks": copy.deepcopy(rows)}


def _new_task(title: str, mode: str, fields: dict) -> dict:
    task = copy.deepcopy(TASK_DEFAULTS)
    task.update(copy.deepcopy(fields))
    task["id"] = uuid.uuid4().hex
    task["title"] = str(title or "").strip() or "未命名数字人任务"
    task["mode"] = mode
    stamp = _now()
    task["created_at"] = stamp
    task["updated_at"] = stamp
    return task


def _normalise(task_id: str, raw: dict) -> dict:
    """读出来时补上缺的字段：老版本/手改过的 task.json 不该让路由 KeyError。"""
    task = copy.deepcopy(TASK_DEFAULTS)
    task.update(copy.deepcopy(raw))
    task["id"] = str(task.get("id") or task_id)
    return task


def _find(rows: list[dict], task_id: str) -> dict | None:
    return next((row for row in rows if str(row.get("id")) == task_id), None)


def _queued(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row.get("status") == STATUS_QUEUED]


def _replace(rows: list[dict], task: dict) -> None:
    for position, row in enumerate(rows):
        if str(row.get("id")) == task["id"]:
            rows[position] = task
            return
    rows.insert(0, task)


def _title_of(rows: list[dict], task_id: str) -> str:
    found = _find(rows, task_id)
    return str(found.get("title") or task_id) if found else task_id


def _validate_fields(fields: dict) -> None:
    for key in MANAGED_FIELDS:
        if key in fields:
            raise TaskStoreError(f"{key} 由存储自己生成，不能手填")
    if "mode" in fields:
        _check_choice("mode", fields["mode"], MODES)
    if "voice_source" in fields:
        _check_choice("voice_source", fields["voice_source"], VOICE_SOURCES)
    if "audio_params" in fields and not isinstance(fields["audio_params"], dict):
        raise TaskStoreError("audio_params 要是一个对象（参数键值对）")


def _check_choice(label: str, value, choices: tuple[str, ...]) -> None:
    if value not in choices:
        raise TaskStoreError(f"{label} 只能是「{'」「'.join(choices)}」，收到「{value}」")
