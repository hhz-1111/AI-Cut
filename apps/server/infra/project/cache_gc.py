"""缓存回收：按 manifest 里的引用做"标记-清除"，删工程时只清真正没人用的对象。

方案 C（2026-11-07 用户拍板）的一部分：
  · `prune_deleted`：删工程后调用。这个工程清单里记的缓存对象，如果没被其它工程引用，
    就从全局缓存目录里删掉；被别工程共用的保留。
  · `collect_old`：按年龄 + 是否被引用回收（脚本 scripts/prune_caches.py 用）。
  · 只碰 `plan_cache/`、`detection_cache/` 这两种"一个对象一个文件"的目录；
    `video_scripts.json` 这类一个文件装多工程数据的缓存不在这里动（删错会连累别人）。

媒体/渲染缓存（预览代理、整行特效、花字）的容量预算回收在 `cache_budget.py`；
开发调试垃圾的清单/清理在 `cache_junk.py`。三个文件各自只管一类回收。
"""

import time
from pathlib import Path

from . import manifest

#: 可以按对象删除的缓存目录（相对 workspace）
OBJECT_CACHE_DIRS = ("plan_cache", "detection_cache")


def prune_deleted(workspace, projects_dir, deleted_manifest: dict | None) -> list[str]:
    """删工程后精确清理：只删"它引用、且没有别的工程引用"的缓存对象。"""
    if deleted_manifest is None:
        return []
    remaining = manifest.referenced_files(projects_dir)
    removed: list[str] = []
    for rel in manifest.cache_files(deleted_manifest):
        if rel in remaining:
            continue
        if _unlink(workspace, rel):
            removed.append(rel)
    return removed


def collect_old(workspace, projects_dir, max_age_days: float = 30.0,
                apply: bool = False) -> list[str]:
    """回收"没被任何工程引用 + 超过 N 天"的缓存对象；apply=False 只返回清单。"""
    referenced = manifest.referenced_files(projects_dir)
    cutoff = time.time() - max_age_days * 24 * 3600
    found: list[str] = []
    for dirname in OBJECT_CACHE_DIRS:
        folder = Path(workspace) / dirname
        if not folder.is_dir():
            continue
        for target in folder.glob("*.json"):
            rel = f"{dirname}/{target.name}"
            if rel in referenced:
                continue
            try:
                if target.stat().st_mtime >= cutoff:
                    continue
            except OSError:
                continue
            found.append(rel)
            if apply:
                target.unlink(missing_ok=True)
    return found


def _unlink(workspace, rel: str) -> bool:
    """只允许删 workspace 下两种缓存目录里的 .json，别让清单 path 跑到别处去。"""
    parts = Path(str(rel)).parts
    if len(parts) != 2 or parts[0] not in OBJECT_CACHE_DIRS or not parts[1].endswith(".json"):
        return False
    root = Path(workspace).resolve()
    target = (root / parts[0] / parts[1]).resolve()
    if root not in target.parents:
        return False
    try:
        target.unlink()
        return True
    except OSError:
        return False
