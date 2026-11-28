"""片段渲染缓存（work/seg_*）的清理：按总大小上限删最久没用的目录。

为什么单独放：段渲染是"选中段预渲"的缓存，不清理会在每个工程里一直堆；
但清理不能动主成片、字幕工作目录和工程 JSON。
"""

import shutil
from pathlib import Path


def segment_dirs(projects_dir) -> list[Path]:
    """所有工程的 work/seg_* 目录。"""
    root = Path(projects_dir)
    return [folder for folder in root.glob("*/output/work/seg_*") if folder.is_dir()]


def prune_segment_cache(projects_dir, max_mb: int) -> dict:
    """超过 max_mb 就按 mtime 从旧到新删；返回删了几个/多少字节。"""
    limit = max(0, int(max_mb)) * 1024 * 1024
    folders = segment_dirs(projects_dir)
    sizes = {folder: _size_of(folder) for folder in folders}
    total = sum(sizes.values())
    removed, freed = 0, 0
    for folder in sorted(folders, key=lambda item: item.stat().st_mtime):
        if total <= limit:
            break
        size = sizes[folder]
        shutil.rmtree(folder, ignore_errors=True)
        total -= size
        removed += 1
        freed += size
    return {"removed": removed, "freed_bytes": freed, "remaining_bytes": total}


def _size_of(folder: Path) -> int:
    return sum(item.stat().st_size for item in folder.rglob("*") if item.is_file())
