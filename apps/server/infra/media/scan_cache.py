"""素材库扫描结果的进程内缓存：按 asset_id 找素材不再每次全库扫描。

为什么单独一个文件：`library.scan` 的职责是"把文件夹扫成 id 表"，这里只负责"扫过
的那份结果什么时候还能用"。混进 library.py 会让它逼近 400 行硬上限。

什么时候失效：目录里的**文件名清单**或**目录 mtime**或 **manifest mtime** 一变就重扫。
新增/删除/改名都会改这三样里的至少一样；只改文件内容不影响 asset_id→路径，
不用重扫（列表接口仍然自己全扫，看到的是最新探测结果）。
"""

import os
import threading
from pathlib import Path

_CACHE_LOCK = threading.RLock()
#: (库根, manifest 名) → (指纹, 上次扫出来的库)。库根有限，加个上限防测试里越攒越多。
_CACHE: dict[tuple[str, str], tuple[tuple, object]] = {}
_MAX_CACHE = 32


def signature_of(root, manifest: str) -> tuple:
    """轻量指纹：只列目录+文件名和目录 mtime，不 stat 每个文件（比全库扫描便宜）。"""
    root = Path(root)
    parts: list[tuple[str, int, tuple[str, ...]]] = []
    for current, dirs, files in os.walk(root):
        dirs.sort()
        try:
            mtime = os.stat(current).st_mtime_ns
        except OSError:
            mtime = 0
        parts.append((os.path.relpath(current, root), mtime, tuple(sorted(files))))
    try:
        manifest_mtime = (root / manifest).stat().st_mtime_ns
    except OSError:
        manifest_mtime = 0
    return (tuple(parts), manifest_mtime)


def remember(root, manifest: str, signature: tuple, library) -> None:
    """库扫描完把结果记下来，下一次查 asset_id 直接用。"""
    with _CACHE_LOCK:
        _CACHE[_key_of(root, manifest)] = (signature, library)
        while len(_CACHE) > _MAX_CACHE:
            _CACHE.pop(next(iter(_CACHE)))


def cached_library(root, manifest: str | None = None):
    """按 asset_id 查素材用的库：指纹没变就复用上次扫描结果，变了就重扫。"""
    from .library import MANIFEST_NAME, LocalLibrary

    manifest = manifest or MANIFEST_NAME
    signature = signature_of(root, manifest)
    with _CACHE_LOCK:
        hit = _CACHE.get(_key_of(root, manifest))
        if hit is not None and hit[0] == signature:
            return hit[1]
    return LocalLibrary.scan(root, manifest)


def clear() -> None:
    """测试用：清空进程内缓存（生产不需要）。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def _key_of(root, manifest: str) -> tuple[str, str]:
    try:
        resolved = str(Path(root).resolve()).lower()
    except OSError:
        resolved = str(root).lower()
    return (resolved, manifest)
