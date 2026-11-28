"""缓存条目的安全文件操作：测量大小、校验路径、删。

预算回收和开发垃圾清理共用这一层。为什么要单独一层：删缓存最怕路径跑出去
（`..`、绝对路径、符号链接/Windows 联接点），安全判断只能写一遍——两处各写一份，
迟早有一处漏。这里所有函数都只做文件系统的事，不关心预算/年龄/档位策略。
"""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
import hashlib

MB = 1024 * 1024


class CachePathError(ValueError):
    """缓存路径不安全/不在白名单；消息要能直接给人看。"""


@dataclass(frozen=True)
class TrimUnit:
    """一个可删除的缓存对象：文件，或一个 key 目录（按整目录计大小）。"""

    path: Path
    size: int
    mtime: float
    tier: int = 0
    kind: str = "file"

    @property
    def mb(self) -> float:
        return self.size / MB


@dataclass(frozen=True)
class RemoveResult:
    removed: list[TrimUnit]
    skipped: list[tuple[TrimUnit, str]]

    @property
    def freed_mb(self) -> float:
        return sum(unit.size for unit in self.removed) / MB


def cache_key(*parts, digest_len: int = 16, algo: str = "sha1") -> str:
    """把业务字段拼成缓存 key（十六进制摘要，默认取前 16 位）。

    parts 之间用 `|` 连接；和以前各处手写的 `sha1(...)[:n]` 逐字节一致。
    """
    raw = "|".join(str(part) for part in parts)
    digest = hashlib.new(algo, raw.encode("utf-8")).hexdigest()
    return digest[:digest_len] if digest_len else digest


def resolve_path(path: Path) -> Path:
    try:
        return Path(path).resolve()
    except OSError as exc:
        raise CachePathError(f"路径解析失败：{path}（{exc}）") from exc


def cache_dir(workspace) -> Path:
    """workspace/cache 的绝对路径；解析到 workspace 外面就拒。"""
    root = Path(workspace).resolve()
    target = root / "cache"
    resolved = resolve_path(target)
    if resolved != target or root not in resolved.parents:
        raise CachePathError(f"workspace 的 cache 目录解析不安全，拒绝操作：{target}")
    return resolved


def resolve_under(base, rel: str, label: str = "缓存目录") -> Path:
    """base/rel 的绝对路径；`..`、绝对路径、符号链接逃逸一律拒。"""
    if Path(str(rel)).is_absolute():
        raise CachePathError(f"{label}不能用绝对路径：{rel}")
    root = Path(base).resolve()
    target = root / str(rel)
    resolved = resolve_path(target)
    if resolved != target or root not in resolved.parents:
        raise CachePathError(f"{label}解析到了外面，拒绝操作：{target}")
    return resolved


def measure(path: Path) -> tuple[int, float]:
    """(总字节数, 最新修改时间)。目录条目按里面所有文件算，mtime 取最新的。

    目录自身的 mtime 不参与：新建/删除临时文件都会刷新它，不代表缓存内容新旧。
    """
    if path.is_file():
        stat = path.stat()
        return stat.st_size, stat.st_mtime
    size = 0
    latest = 0.0
    for child in walk_files(path):
        stat = child.stat()
        size += stat.st_size
        latest = max(latest, stat.st_mtime)
    return size, latest or path.stat().st_mtime


def walk_files(root: Path):
    """遍历目录下的文件；符号链接/联接点一律不跟（可能跑到别的盘）。"""
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            target = Path(entry.path)
            if is_link(target):
                continue
            if entry.is_dir(follow_symlinks=False):
                stack.append(target)
            else:
                yield target


def is_link(path: Path) -> bool:
    """符号链接和 Windows 联接点都当链接。"""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def remove_unit(unit: TrimUnit) -> None:
    if unit.kind == "dir":
        shutil.rmtree(unit.path)
    else:
        unit.path.unlink()


def check_unit(root: Path, target: Path) -> str:
    """删之前再校验一次：必须在缓存根内部、不是链接、目录里也没有链接。"""
    if is_link(target):
        return "条目是符号链接/联接点"
    try:
        resolved = target.resolve()
        root_resolved = root.resolve()
    except OSError as exc:
        return f"解析路径失败：{exc}"
    if resolved == root_resolved or root_resolved not in resolved.parents:
        return "条目不在缓存目录里"
    if target.is_dir() and contains_link(target):
        return "目录里含符号链接/联接点"
    return ""


def contains_link(root: Path) -> bool:
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            target = Path(entry.path)
            if is_link(target):
                return True
            if entry.is_dir(follow_symlinks=False):
                stack.append(target)
    return False
