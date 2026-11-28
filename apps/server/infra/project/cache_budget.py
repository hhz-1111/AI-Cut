"""媒体/渲染缓存的容量预算回收：按年龄 + 保护期 + LRU + 档位优先，默认只出计划。

三档画质（540/720/1080）上线后，预览代理、整行特效、花字缓存会按档位多份并存；
不给上限就会无界增长。规则：
  · 先删"超过上限年龄"的条目；仍超预算，再按 LRU 删到预算内；
  · 最近 `protect_days` 天写过的条目一律不动（保守：正在用的多半是新的）；
  · 调用方传 keep 保护正在用的（同路径、祖先/后代都算保护）；
  · preview_proxy 有档位优先：先删 1080p-fallback，再 720p，最后 540p
    （540p 最常用、重转最便宜；档位靠读 mp4 头的 tkhd 高度判，不依赖 ffprobe）。

危险路径防护：目录只能从 BUDGET_CACHES 白名单里选（命令行没有自由路径参数），
解析后必须严格落在 workspace 内；删每条之前再由 cache_fs 校验一次。
"""

import time
from dataclasses import dataclass, replace
from pathlib import Path

from .cache_fs import (
    MB, CachePathError, RemoveResult, TrimUnit, check_unit, is_link, measure,
    remove_unit, resolve_path, resolve_under,
)
from .cache_tiers import mp4_tier

#: 受预算管理的缓存：名字 → workspace 下的相对目录。只认这张表。
BUDGET_CACHES = {
    "preview_proxy": "cache/preview_proxy",
    "effect": "cache/effect",
    "huazi": "cache/huazi",
}


@dataclass(frozen=True)
class CachePolicy:
    """一个目录的回收规则；默认值在 DEFAULT_POLICIES，脚本参数可临时覆盖。"""

    name: str
    rel: str
    budget_mb: int
    max_age_days: float
    protect_days: float
    #: 1 = 顶层条目就是一个缓存对象；2 = 顶层文件 + 顶层目录的子条目（huazi 按种类分组）
    unit_level: int = 1
    #: 有档位的缓存（预览代理）：删的时候先删高画质 fallback
    tiered: bool = False


DEFAULT_POLICIES = {
    "preview_proxy": CachePolicy("preview_proxy", "cache/preview_proxy",
                                 1024, 30.0, 3.0, tiered=True),
    "effect": CachePolicy("effect", "cache/effect", 2048, 30.0, 3.0),
    "huazi": CachePolicy("huazi", "cache/huazi", 1024, 30.0, 3.0, unit_level=2),
}


@dataclass
class TrimPlan:
    policy: CachePolicy
    root: Path
    units: list[TrimUnit]
    keep_count: int
    expired: list[TrimUnit]
    over_budget: list[TrimUnit]
    total_bytes: int

    @property
    def total_mb(self) -> float:
        return self.total_bytes / MB

    @property
    def selected(self) -> list[TrimUnit]:
        return self.expired + self.over_budget

    @property
    def freed_mb(self) -> float:
        return sum(unit.size for unit in self.selected) / MB

    @property
    def remaining_mb(self) -> float:
        return (self.total_bytes - sum(unit.size for unit in self.selected)) / MB


def policy_of(name: str, budget_mb=None, max_age_days=None, protect_days=None) -> CachePolicy:
    policy = DEFAULT_POLICIES.get(name)
    if policy is None:
        raise CachePathError(f"不是受管理的缓存目录：{name}（只认 {'、'.join(BUDGET_CACHES)}）")
    return replace(
        policy,
        budget_mb=policy.budget_mb if budget_mb is None else int(budget_mb),
        max_age_days=policy.max_age_days if max_age_days is None else float(max_age_days),
        protect_days=policy.protect_days if protect_days is None else float(protect_days))


def cache_root(workspace, name: str) -> Path:
    """白名单缓存目录的绝对路径；名字不在表里、或解析后跑出 workspace 都直接拒。"""
    policy = policy_of(name)
    return resolve_under(workspace, policy.rel, label=f"缓存目录 {name} ")


def plan_trim(workspace, name: str, keep=(), *, budget_mb: int | None = None,
              max_age_days: float | None = None, protect_days: float | None = None,
              now: float | None = None) -> TrimPlan:
    """算这一轮该删谁（不删盘）。同输入同 now，结果稳定可复跑。"""
    policy = policy_of(name, budget_mb, max_age_days, protect_days)
    root = cache_root(workspace, name)
    now = time.time() if now is None else now
    units = _scan_units(policy, root)
    keeps = _keep_paths(workspace, keep)
    eligible = [unit for unit in units if not _protected(unit.path, keeps)]
    expired = sorted((unit for unit in eligible
                      if _age_days(unit, now) > policy.max_age_days),
                     key=lambda unit: unit.mtime)
    remaining = sum(unit.size for unit in units) - sum(unit.size for unit in expired)
    done = set(expired)
    pool = sorted((unit for unit in eligible
                   if unit not in done and _age_days(unit, now) >= policy.protect_days),
                  key=_deletion_key)
    over_budget: list[TrimUnit] = []
    for unit in pool:
        if remaining <= policy.budget_mb * MB:
            break
        over_budget.append(unit)
        remaining -= unit.size
    return TrimPlan(policy=policy, root=root, units=units,
                    keep_count=len(units) - len(eligible), expired=expired,
                    over_budget=over_budget,
                    total_bytes=sum(unit.size for unit in units))


def apply_trim(plan: TrimPlan) -> RemoveResult:
    """真删计划里的条目。每条都重新校验路径，校验不过就跳过（不冒险）。"""
    removed: list[TrimUnit] = []
    skipped: list[tuple[TrimUnit, str]] = []
    for unit in plan.selected:
        reason = check_unit(plan.root, unit.path)
        if reason:
            skipped.append((unit, reason))
            continue
        try:
            remove_unit(unit)
        except OSError as exc:
            skipped.append((unit, f"删不掉：{exc}"))
            continue
        removed.append(unit)
    return RemoveResult(removed=removed, skipped=skipped)


def _scan_units(policy: CachePolicy, root: Path) -> list[TrimUnit]:
    if not root.is_dir():
        return []
    units: list[TrimUnit] = []
    for path in _unit_paths(root, policy.unit_level):
        size, mtime = measure(path)
        units.append(TrimUnit(path=path, size=size, mtime=mtime,
                              tier=mp4_tier(path) if policy.tiered else 0,
                              kind="dir" if path.is_dir() else "file"))
    return units


def _unit_paths(root: Path, level: int):
    """回收条目：level=1 顶层条目；level=2 顶层文件 + 顶层目录的子条目。"""
    for entry in root.iterdir():
        if entry.name.startswith(".") or is_link(entry):
            continue  # 点开头是进程间临时文件；链接可能跑出 workspace
        if level == 1 or entry.is_file():
            yield entry
            continue
        children = [child for child in entry.iterdir()
                    if not child.name.startswith(".") and not is_link(child)]
        yield from children if children else [entry]


def _keep_paths(workspace, keep) -> set[Path]:
    """keep 里的相对路径按 workspace 解析。"""
    base = Path(workspace).resolve()
    paths: set[Path] = set()
    for item in keep or ():
        target = Path(item)
        if not target.is_absolute():
            target = base / target
        paths.add(resolve_path(target))
    return paths


def _protected(path: Path, keeps: set[Path]) -> bool:
    if not keeps:
        return False
    resolved = resolve_path(path)
    return any(resolved == keep or keep in resolved.parents or resolved in keep.parents
               for keep in keeps)


def _age_days(unit: TrimUnit, now: float) -> float:
    return (now - unit.mtime) / 86400


def _deletion_key(unit: TrimUnit) -> tuple:
    # 档位高的先删（tier 2 = 1080p fallback），同档位最旧的先删
    return (-unit.tier, unit.mtime)
