"""上传暂存区：文件先落这儿，用户确认分类之后才挪进素材库。

**为什么要有暂存**：上传流程是「选文件 → AI 认出分类 → 人确认/改 → 才算上传」。
确认之前不该进库 —— 一旦进 `library/`，配镜就可能挑到一条用户还没要的素材。

暂存放在 `workspace/staging/`：不参与扫盘、不进版本库；确认或撤销时整个目录删掉。
索引原子写 + 线程锁 —— 批量上传时好几个请求会同时进来。
"""

import shutil
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from .project.json_io import read_json, write_json_atomic

from .media.naming import safe_filename

INDEX_NAME = "index.json"

#: 暂存超过这么久没确认就当垃圾清掉（用户关掉页面就走了，不会回来点确认）
STALE_HOURS = 12


class StagingStore:
    def __init__(self, root, clock=None) -> None:
        self._root = Path(root)
        self._index = self._root / INDEX_NAME
        self._clock = clock or _now
        self._lock = threading.Lock()

    def create(self, filename: str, project: str) -> tuple[str, Path]:
        """占一个新位置：返回（staging_id, 文件该写到哪个路径）。

        先占位置再写文件：写大文件要几秒，这期间别的请求也要看到这一条
        （否则并发上传会各自算出"还能再传 20 条"）。
        """
        with self._lock:
            items = self._prune(_read(self._index))
            staging_id = uuid.uuid4().hex[:12]
            folder = self._root / staging_id
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / safe_filename(filename)
            items.append({"staging_id": staging_id, "filename": filename,
                          "project": project, "relative": target.name,
                          "created_at": self._clock()})
            _write(self._index, items)
            return staging_id, target

    def finish(self, staging_id: str, **fields) -> dict:
        """文件写完、首帧和 AI 识别都拿到之后，把结果补进索引。"""
        with self._lock:
            items = _read(self._index)
            row = _find(items, staging_id)
            if row is None:
                raise KeyError(f"暂存区里没有 {staging_id}（可能已经超时清掉了）")
            row.update(fields)
            _write(self._index, items)
            return row

    def list(self, project: str = "") -> list[dict]:
        with self._lock:
            items = self._prune(_read(self._index))
        return [item for item in items if not project or item["project"] == project]

    def count(self, project: str = "") -> int:
        return len(self.list(project))

    def row_of(self, staging_id: str) -> dict | None:
        return _find(self.list(), staging_id)

    def path_of(self, row: dict) -> Path:
        return self._root / row["staging_id"] / row["relative"]

    def thumb_of(self, staging_id: str) -> Path:
        return self._root / staging_id / "thumb.jpg"

    def take(self, staging_id: str) -> dict | None:
        """确认上传：把这一条从索引里取走（文件由调用方搬进素材库）。"""
        with self._lock:
            items = _read(self._index)
            row = _find(items, staging_id)
            if row is None:
                return None
            _write(self._index, [item for item in items
                                 if item["staging_id"] != staging_id])
            return row

    def drop(self, staging_id: str) -> bool:
        """撤销一条：索引和文件一起删。"""
        if self.take(staging_id) is None:
            return False
        self.discard_folder(staging_id)
        return True

    def discard_folder(self, staging_id: str) -> None:
        """把暂存目录整个删掉（文件已经搬走、或者用户撤掉了）。"""
        shutil.rmtree(self._root / staging_id, ignore_errors=True)

    def _prune(self, items: list[dict]) -> list[dict]:
        """清掉超时没确认的，顺手把目录删掉。返回剩下的。"""
        latest = _parse(self._clock())
        keep: list[dict] = []
        for item in items:
            created = _parse(str(item.get("created_at", "")))
            if latest and created and latest - created > timedelta(hours=STALE_HOURS):
                shutil.rmtree(self._root / item["staging_id"], ignore_errors=True)
                continue
            keep.append(item)
        return keep


def _find(items: list[dict], staging_id: str) -> dict | None:
    return next((item for item in items if item["staging_id"] == staging_id), None)


def _read(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return read_json(path)


def _write(path: Path, items: list[dict]) -> None:
    write_json_atomic(path, items)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
