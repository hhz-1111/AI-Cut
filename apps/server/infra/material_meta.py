"""上传人元数据：asset_id → {uploaded_by, uploaded_at}。

素材库按文件扫盘，文件本身不记是谁传的；这张表补上"谁传的、什么时候传的"。
老素材不在表里，列表接口就回空 —— 不能瞎猜。

放 workspace/materials_meta.json，原子写、加线程锁：上传和列表可能同时发生。
"""

import threading
from datetime import datetime
from pathlib import Path
from .project.json_io import read_json, write_json_atomic


class MaterialMeta:
    def __init__(self, path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def load(self) -> dict[str, dict]:
        with self._lock:
            return _read(self._path)

    def record(self, asset_id: str, uploaded_by: str = "",
               uploaded_at: str = "") -> None:
        with self._lock:
            items = _read(self._path)
            items[asset_id] = {
                "uploaded_by": uploaded_by,
                "uploaded_at": uploaded_at or _now(),
            }
            _write(self._path, items)


    def forget(self, asset_id: str) -> None:
        """素材挪了目录（asset_id 跟着路径变），把旧 id 的记录去掉，别留孤儿。"""
        with self._lock:
            items = _read(self._path)
            if items.pop(asset_id, None) is not None:
                _write(self._path, items)


def _read(path: Path) -> dict:
    if not path.is_file():
        return {}
    return read_json(path)


def _write(path: Path, items: dict) -> None:
    write_json_atomic(path, items)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
