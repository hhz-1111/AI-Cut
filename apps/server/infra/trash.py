"""回收站：删除不再硬删，把文件挪进 workspace/trash/<trash_id>/<原相对路径>。

素材是用户一条条整理出来的，误删一条要重新找、重新传，很麻烦。所以先留着，
索引里记清来源位置和上传人，恢复时原样搬回去。

索引 atomically 写、加线程锁：删除/恢复/列表三个请求可能同时来。
"""

import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path
from .project.json_io import read_json, write_json_atomic

from .media import LibraryEntry
from .media.naming import free_path

INDEX_NAME = "index.json"


class TrashStore:
    def __init__(self, root, library_dir) -> None:
        self._root = Path(root)
        self._library = Path(library_dir)
        self._index = self._root / INDEX_NAME
        self._lock = threading.Lock()

    def trash(self, entry: LibraryEntry, uploaded_by: str = "",
              uploaded_at: str = "") -> dict:
        with self._lock:
            items = _read(self._index)
            item = _item_of(entry, self._library, uploaded_by, uploaded_at)
            target = self._root / item["trash_id"] / item["relative"]
            target.parent.mkdir(parents=True, exist_ok=True)
            entry.path.replace(target)
            items.append(item)
            _write(self._index, items)
            return item

    def list(self) -> list[dict]:
        with self._lock:
            items = _read(self._index)
        return sorted(items, key=lambda item: item["trashed_at"], reverse=True)

    def restore(self, trash_id: str) -> dict | None:
        """挪回原相对路径；原位置被占用就加 (2)。找不到返回 None。"""
        with self._lock:
            items = _read(self._index)
            item = next((row for row in items if row["trash_id"] == trash_id), None)
            if item is None:
                return None

            source = self._root / trash_id / item["relative"]
            target = self._target_of(item["relative"])
            target.parent.mkdir(parents=True, exist_ok=True)
            source.replace(target)
            _write(self._index, [row for row in items if row["trash_id"] != trash_id])
            shutil.rmtree(self._root / trash_id, ignore_errors=True)
            relative = target.relative_to(self._library).as_posix()
            return {**item, "restored_relative": relative}

    def _target_of(self, relative: str) -> Path:
        target = self._library / relative
        return free_path(target.parent, target.name)


def _item_of(entry: LibraryEntry, library: Path, uploaded_by: str,
             uploaded_at: str) -> dict:
    return {
        "trash_id": "tr_" + uuid.uuid4().hex[:12],
        "asset_id": entry.asset_id,
        "filename": entry.filename,
        "project": entry.project,
        "category": entry.category,
        "trashed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "uploaded_by": uploaded_by,
        "uploaded_at": uploaded_at,
        "relative": entry.path.relative_to(library).as_posix(),
    }


def _read(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return read_json(path)


def _write(path: Path, items: list[dict]) -> None:
    write_json_atomic(path, items)
