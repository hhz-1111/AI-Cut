"""清花字 PNG 缓存（预览和出片共用 workspace/cache/huazi）。

为什么需要：花字是"一行一张整画布 PNG"，改字/换字号/拖位置都会生成新 key，
缓存只增不减。默认保留最近 14 天、总量不超过 200MB，两个上限哪个先到就清哪个。

跑法：
    .venv\\Scripts\\python.exe scripts\\prune_huazi_cache.py          # 按默认值清
    .venv\\Scripts\\python.exe scripts\\prune_huazi_cache.py --days 7 --max-mb 100
    .venv\\Scripts\\python.exe scripts\\prune_huazi_cache.py --dry-run  # 只看会删多少
"""

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "workspace" / "cache" / "huazi"
DEFAULT_DAYS = 14
DEFAULT_MAX_MB = 200


def cache_files(folder: Path) -> list[tuple[Path, int, float]]:
    """(文件, 字节数, 修改时间)。只看 .png，别的文件不动。"""
    if not folder.is_dir():
        return []
    rows = []
    for path in folder.glob("*.png"):
        try:
            stat = path.stat()
        except OSError:
            continue
        rows.append((path, stat.st_size, stat.st_mtime))
    return rows


def pick_by_age(files, days: int) -> list[Path]:
    limit = time.time() - days * 86400
    return [path for path, _, mtime in files if mtime < limit]


def pick_by_size(files, max_mb: int) -> list[Path]:
    """按"最久没用的先删"凑到总量上限以内。"""
    limit = max_mb * 1024 * 1024
    total = sum(size for _, size, _ in files)
    if total <= limit:
        return []
    victims = []
    for path, size, _ in sorted(files, key=lambda row: row[2]):
        if total <= limit:
            break
        victims.append(path)
        total -= size
    return victims


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="清花字 PNG 缓存")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS,
                        help=f"多少天没用的删掉（默认 {DEFAULT_DAYS}）")
    parser.add_argument("--max-mb", type=int, default=DEFAULT_MAX_MB,
                        help=f"缓存总量上限 MB（默认 {DEFAULT_MAX_MB}）")
    parser.add_argument("--cache", type=Path, default=CACHE, help="缓存目录")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不删")
    args = parser.parse_args(argv)

    files = cache_files(args.cache)
    if not files:
        print(f"花字缓存是空的：{args.cache}")
        return 0
    victims = {path for path in pick_by_age(files, args.days)}
    victims.update(pick_by_size(files, args.max_mb))
    total = sum(size for _, size, _ in files)
    print(f"缓存 {len(files)} 张 / {total / 1024 / 1024:.1f}MB，"
          f"要清 {len(victims)} 张 / {sum(s for p, s, _ in files if p in victims) / 1024 / 1024:.1f}MB")
    if args.dry_run:
        print("（--dry-run：没有真删）")
        return 0
    for path in victims:
        try:
            path.unlink()
        except OSError as exc:
            print(f"删不掉 {path.name}：{exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
