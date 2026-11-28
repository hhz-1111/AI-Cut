"""缓存回收工具：分析缓存标记-清除 + 媒体/渲染缓存预算回收 + 开发垃圾清单。

默认**只打印计划**，`--apply` 才真删；删的永远只是缓存（工程/素材/成片碰不到）：
  · 分析缓存：没人引用 + 超过 N 天的 `plan_cache/`、`detection_cache/` json；
  · 媒体缓存：`cache/preview_proxy`、`cache/effect`、`cache/huazi` 按预算/年龄/档位回收；
  · 开发垃圾候选：`cache` 顶层除产品白名单（`huazi`/`effect`/`preview_proxy`/`style_probe`）
    以外的目录全部列出来（分"调参残留"/"未知"两类，带大小和代码引用检查），只有
    `--apply --dev-junk` 才删；有代码引用的目录拒绝删。

三档画质（540/720/1080）上线后代理和特效缓存会多份并存；默认预算/保护期见
`apps/server/infra/project/cache_budget.py`，用 `--budget-mb` / `--max-age-days` /
`--protect-days` 临时覆盖。

用法（仓库根目录）：
  .venv\\Scripts\\python.exe scripts\\prune_caches.py                    # 全部干跑
  .venv\\Scripts\\python.exe scripts\\prune_caches.py --apply            # 真删缓存
  .venv\\Scripts\\python.exe scripts\\prune_caches.py --apply --dev-junk # 连开发垃圾一起删
  .venv\\Scripts\\python.exe scripts\\prune_caches.py --no-media --days 7  # 只清没人引用的分析 json
  .venv\\Scripts\\python.exe scripts\\prune_caches.py --keep cache/preview_proxy/abc.mp4
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps"))

from server.infra.config import AppConfig
from server.infra.project import cache_budget, cache_gc, cache_junk

DEFAULT_AGE_DAYS = 30.0
MAX_LISTED = 20
TIER_TEXT = {0: "540p/未知", 1: "720p", 2: "1080p-fallback"}


def main() -> int:
    args = _parse_args()
    if args.apply and args.dry_run:
        print("--apply 和 --dry-run 只能选一个")
        return 2
    root = Path(args.root).resolve()
    config = AppConfig.load(root)
    workspace = config.library_dir.parent
    apply = bool(args.apply)
    print(f"模式：{'实删' if apply else '干跑（加 --apply 才删）'}；workspace={workspace}")

    media_mb = _run_media(workspace, args, apply) if args.media else 0.0
    plan_mb = _run_plan_cache(workspace, config, args, apply)
    junk_mb = _run_dev_junk(root, workspace, args, apply)
    _print_review(workspace)
    print(f"\n合计可释放约 {media_mb + plan_mb + junk_mb:.1f}MB"
          f"（媒体 {media_mb:.1f} / 分析 {plan_mb:.1f} / 开发垃圾 {junk_mb:.1f}）")
    if not apply:
        print("干跑结束，没删任何东西。")
    return 0


def _run_media(workspace, args, apply: bool) -> float:
    freed = 0.0
    print("\n== 媒体/渲染缓存预算 ==")
    for name in cache_budget.BUDGET_CACHES:
        plan = cache_budget.plan_trim(
            workspace, name, keep=args.keep, budget_mb=args.budget_mb,
            max_age_days=args.max_age_days, protect_days=args.protect_days)
        _print_plan(workspace, plan)
        if apply:
            result = cache_budget.apply_trim(plan)
            _print_removed(result)
            freed += result.freed_mb
        else:
            freed += plan.freed_mb
    return freed


def _print_plan(workspace, plan) -> None:
    policy = plan.policy
    state = ("预算内（健康）" if plan.total_mb <= policy.budget_mb
             else f"超预算 {plan.total_mb - policy.budget_mb:.1f}MB")
    print(f"{policy.name}: {plan.total_mb:.1f}MB / {len(plan.units)} 项 / 预算 {policy.budget_mb}MB"
          f" / keep {plan.keep_count} 项 / 超龄 {len(plan.expired)} 项"
          f" / 超预算 {len(plan.over_budget)} 项 / {state}")
    for unit in plan.selected[:MAX_LISTED]:
        tier = f"  档位={TIER_TEXT.get(unit.tier, unit.tier)}" if policy.tiered else ""
        print(f"  - {_rel(workspace, unit.path)}  {unit.mb:.2f}MB{tier}  "
              f"{_age_text(unit.mtime)}")
    if len(plan.selected) > MAX_LISTED:
        print(f"  …还有 {len(plan.selected) - MAX_LISTED} 项")


def _run_plan_cache(workspace, config, args, apply: bool) -> float:
    age = DEFAULT_AGE_DAYS if args.max_age_days is None else args.max_age_days
    print(f"\n== 分析缓存（没有工程引用 + 超过 {age:g} 天） ==")
    found = cache_gc.collect_old(workspace, config.projects_dir, max_age_days=age)
    if not found:
        print("  没有要删的")
        return 0.0
    freed = sum(_file_size(workspace / rel) for rel in found) / (1024 * 1024)
    for rel in found[:MAX_LISTED]:
        print(f"  - {rel}")
    if len(found) > MAX_LISTED:
        print(f"  …还有 {len(found) - MAX_LISTED} 个")
    if apply:
        cache_gc.collect_old(workspace, config.projects_dir, max_age_days=age, apply=True)
        print(f"  已删除 {len(found)} 个，释放 {freed:.2f}MB")
    else:
        print(f"  可释放 {freed:.2f}MB")
    return freed


def _run_dev_junk(root, workspace, args, apply: bool) -> float:
    print("\n== 开发垃圾候选（workspace/cache 顶层，产品白名单除外） ==")
    product = "、".join(cache_junk.PRODUCT_CACHES)
    print(f"  产品白名单（永不删）：{product}（style_probe 是量测缓存，只报告）")
    units = cache_junk.dev_junk_units(workspace)
    if not units:
        print("  cache 顶层只有产品缓存，没有候选")
        return 0.0
    hits = cache_junk.code_reference_hits(root, [unit.path.name for unit in units])
    blocked = {unit.path.name for unit in units if hits[unit.path.name]}
    _print_junk(units, hits)
    print("  代码引用检查：apps/ + scripts/ 里把这些名字当缓存路径用的地方 = 0 才可删")
    if blocked:
        print(f"  [注意] 有代码引用，拒绝删：{'、'.join(sorted(blocked))}")
    deletable = [unit for unit in units if unit.path.name not in blocked]
    freed = sum(unit.mb for unit in deletable)
    if not args.dev_junk:
        print(f"  只列清单；加 --apply --dev-junk 才删（0 引用候选共 {freed:.2f}MB）")
        return 0.0
    if not apply:
        print(f"  加 --apply 真删，预计释放 {freed:.2f}MB")
        return freed
    result = cache_junk.remove_dev_junk(workspace, protect=blocked)
    _print_removed(result)
    return result.freed_mb


def _print_junk(units, hits) -> None:
    groups: dict[str, list] = {}
    for unit in units:
        groups.setdefault(cache_junk.dev_junk_category(unit.path.name), []).append(unit)
    for category in ("调参残留", "未知"):
        rows = groups.get(category, [])
        if not rows:
            continue
        print(f"  [{category}] {len(rows)} 个，共 {sum(unit.mb for unit in rows):.2f}MB")
        for unit in rows:
            refs = hits[unit.path.name]
            state = f"[注意] 代码引用 {len(refs)} 处：{'、'.join(refs[:3])}" if refs else "代码引用 0 处"
            print(f"    {unit.path.name}  {unit.mb:.2f}MB  {state}")


def _print_review(workspace) -> None:
    print("\n== 产品缓存提示（不参与回收，别手动删） ==")
    units = cache_junk.review_units(workspace)
    if not units:
        print("  （workspace/cache 下没有需要提示的产品缓存）")
    for unit in units:
        print(f"  {unit.path.name}  {unit.mb:.2f}MB  （字幕样式量测结果，"
              f"infra/subtitle/measure_cache.py；删了要重量一次）")


def _print_removed(result) -> None:
    print(f"  实际删除 {len(result.removed)} 项，释放 {result.freed_mb:.2f}MB")
    for unit, reason in result.skipped:
        print(f"  跳过：{unit.path}（{reason}）")


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _rel(workspace, path: Path) -> str:
    try:
        return str(Path(path).relative_to(Path(workspace)))
    except ValueError:
        return str(path)


def _age_text(mtime: float) -> str:
    days = (time.time() - mtime) / 86400
    return f"{days:.1f} 天前"


def _parse_args():
    parser = argparse.ArgumentParser(description="缓存回收（默认只干跑）")
    parser.add_argument("--root", default=".", help="仓库根目录（默认当前目录）")
    parser.add_argument("--apply", action="store_true", help="真的删（默认只打印计划）")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划（默认行为）")
    parser.add_argument("--budget-mb", type=int, default=None,
                        help="媒体缓存预算 MB（覆盖三个目录的默认值）")
    parser.add_argument("--max-age-days", type=float, default=None,
                        help="超过这么多天就删（默认按目录策略，分析缓存默认 30）")
    parser.add_argument("--days", type=float, dest="max_age_days",
                        help="--max-age-days 的旧名字")
    parser.add_argument("--protect-days", type=float, default=None,
                        help="最近这么多天一律不动（默认按目录策略）")
    parser.add_argument("--no-media", dest="media", action="store_false",
                        help="不碰媒体/渲染缓存，只清分析缓存")
    parser.add_argument("--include-media", dest="media", action="store_true",
                        help="清媒体/渲染缓存（默认）")
    parser.set_defaults(media=True)
    parser.add_argument("--keep", action="append", default=[], metavar="PATH",
                        help="保护路径（可重复；相对路径按 workspace 解析）")
    parser.add_argument("--dev-junk", action="store_true",
                        help="连同开发垃圾清理（要配合 --apply）")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(main())
