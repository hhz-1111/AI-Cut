"""清整行特效烘焙缓存（workspace/cache/effect/<key>/）。

为什么需要：一行 60 帧的 qtrle mov 加帧 PNG，改字/换字号/改位置都会生成新 key；
一个 key 轻松几十 MB。默认保留最近 7 天、总量不超过 1000MB。

跑法：
    .venv\\Scripts\\python.exe scripts\\prune_effect_cache.py --dry-run
    .venv\\Scripts\\python.exe scripts\\prune_effect_cache.py --days 3 --max-mb 500
"""

import argparse
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "workspace" / "cache" / "effect"
DEFAULT_DAYS = 7
DEFAULT_MAX_MB = 1000


def cache_entries(folder: Path) -> list[tuple[Path, int, float]]:
    """(目录, 字节数, 最近修改时间)。只认 16 位 hex 的烘焙目录。"""
    if not folder.is_dir():
        return []
    rows = []
    for path in folder.iterdir():
        if not path.is_dir() or len(path.name) != 16:
            continue
        size = 0
        latest = 0.0
        for item in path.rglob("*"):
            try:
                stat = item.stat()
            except OSError:
                continue
            size += stat.st_size
            latest = max(latest, stat.st_mtime)
        rows.append((path, size, latest))
    return rows


def pick(entries, days: int, max_mb: int) -> list[Path]:
    victims = {path for path, _, mtime in entries
               if mtime < time.time() - days * 86400}
    total = sum(size for _, size, _ in entries)
    limit = max_mb * 1024 * 1024
    for path, size, _ in sorted(entries, key=lambda row: row[2]):
        if total <= limit:
            break
        if path not in victims:
            victims.add(path)
            total -= size
    return list(victims)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="清整行特效烘焙缓存")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS,
                        help=f"多少天没用的删掉（默认 {DEFAULT_DAYS}）")
    parser.add_argument("--max-mb", type=int, default=DEFAULT_MAX_MB,
                        help=f"缓存总量上限 MB（默认 {DEFAULT_MAX_MB}）")
    parser.add_argument("--cache", type=Path, default=CACHE, help="缓存目录")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不删")
    args = parser.parse_args(argv)

    entries = cache_entries(args.cache)
    if not entries:
        print(f"整行特效缓存是空的：{args.cache}")
        return 0
    victims = pick(entries, args.days, args.max_mb)
    total = sum(size for _, size, _ in entries)
    freed = sum(size for path, size, _ in entries if path in victims)
    print(f"缓存 {len(entries)} 份 / {total / 1024 / 1024:.1f}MB，"
          f"要清 {len(victims)} 份 / {freed / 1024 / 1024:.1f}MB")
    if args.dry_run:
        print("（--dry-run：没有真删）")
        return 0
    for path in victims:
        try:
            shutil.rmtree(path)
        except OSError as exc:
            print(f"删不掉 {path.name}：{exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
