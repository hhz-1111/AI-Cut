"""修复工程/历史里失效的空镜 asset_id：库改名后旧 id 会指向不存在的路径。

默认 **dry-run**（只打印要改什么），`--apply` 才写；写前把每个文件备份到
`workspace/reports/asset_ref_repair_<日期>/`。规则和后端采纳时一致：
**只有按文件名（去后缀）唯一匹配才修**，多候选/无候选只报告、不猜、不写。

用法：
  .venv\\Scripts\\python.exe scripts\\repair_asset_refs.py
  .venv\\Scripts\\python.exe scripts\\repair_asset_refs.py --apply

不依赖 ffmpeg/GPU，只扫盘 + 读 JSON。
"""

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.media.library import LocalLibrary  # noqa: E402

ASSET_KEY = "asset_id"


def main(argv=None) -> int:
    args = parse_args(argv)
    stamp = datetime.now().strftime("%Y%m%d")
    out = Path(args.out) if args.out else (
        ROOT / "workspace/reports" / f"asset_ref_repair_{stamp}")
    report = run(Path(args.projects), Path(args.library), out,
                 apply=args.apply, verbose=True)
    print(f"\n总结：扫 {report['files']} 个文件，"
          f"{'修复' if args.apply else '将修复'} {report['changes']} 处，"
          f"失败/歧义 {report['issues']} 处"
          + (f"；备份在 {out}" if args.apply and report["changes"] else ""))
    return 0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="修复失效的空镜 asset_id")
    parser.add_argument("--projects", default=str(ROOT / "workspace/projects"))
    parser.add_argument("--library", default=str(ROOT / "workspace/library"))
    parser.add_argument("--out", default="", help="备份目录（默认按日期）")
    parser.add_argument("--apply", action="store_true", help="真正写文件（默认只预览）")
    return parser.parse_args(argv)


def run(projects_dir: Path, library_dir: Path, out: Path, *, apply: bool,
        verbose: bool = False) -> dict:
    """扫工程且按需写回；返回 {files, changes, issues, details}。"""
    library = LocalLibrary.scan(library_dir)
    by_name = by_filename(library.entries())
    files = project_files(projects_dir)
    changes, issues = [], []
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        file_changes, file_issues = repair_tree(data, library, by_name)
        issues.extend({"file": str(path), **item} for item in file_issues)
        if not file_changes:
            continue
        changes.extend({"file": str(path), **item} for item in file_changes)
        if verbose:
            print_file(path, projects_dir, file_changes)
        if apply:
            backup(path, projects_dir, out)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    if verbose:
        print_issues(issues)
    return {"files": len(files), "changes": len(changes),
            "issues": len(issues), "details": changes, "failures": issues}


def project_files(projects_dir: Path) -> list[Path]:
    """工程主文件 + 所有历史快照。"""
    if not projects_dir.is_dir():
        return []
    files = list(projects_dir.glob("*/project.json"))
    files += list(projects_dir.glob("*/history/*.json"))
    return sorted(files)


def by_filename(entries) -> dict[str, list]:
    table: dict[str, list] = {}
    for entry in entries:
        table.setdefault(Path(entry.filename).stem.casefold(), []).append(entry)
    return table


def repair_tree(data, library, by_name: dict) -> tuple[list, list]:
    """递归找所有 asset_id；返回 (change, issue)，change/issue 都是 dict。"""
    changes, issues = [], []
    for row, key, path in walk_asset_ids(data):
        old = str(row.get(key, ""))
        if not old or library.has(old):
            continue
        candidates = by_name.get(Path(old.replace("\\", "/")).stem.casefold(), [])
        if len(candidates) != 1:
            issues.append({"path": path, "old": old,
                           "candidates": [entry.asset_id for entry in candidates]})
            continue
        row[key] = candidates[0].asset_id
        changes.append({"path": path, "old": old, "new": row[key]})
    return changes, issues


def walk_asset_ids(node, prefix: str = "$"):
    """遍历出 (父 dict, 键, 可读路径) —— 只认字面 asset_id 字段。"""
    if isinstance(node, dict):
        for key, value in node.items():
            path = f"{prefix}.{key}"
            if key == ASSET_KEY and isinstance(value, str):
                yield node, key, path
            else:
                yield from walk_asset_ids(value, path)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from walk_asset_ids(value, f"{prefix}[{index}]")


def backup(path: Path, projects_dir: Path, out: Path) -> Path:
    """按工程目录 + 原相对路径备份，历史文件不互相覆盖。"""
    relative = path.relative_to(projects_dir)
    target = out / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target)
    return target


def print_file(path: Path, projects_dir: Path, changes: list) -> None:
    project = path.relative_to(projects_dir).parts[0]
    print(f"\n{project}/{path.name}:")
    for item in changes:
        print(f"  {item['path']}: {item['old']}  ->  {item['new']}")


def print_issues(issues: list) -> None:
    if not issues:
        return
    print("\n需要人工处理的（多候选/无候选，未写）：")
    for item in issues:
        old = item["old"]
        candidates = item["candidates"]
        if candidates:
            print(f"  {item['file']} {item['path']}: {old} 有 {len(candidates)} 个同名候选")
            for candidate in candidates:
                print(f"    - {candidate}")
        else:
            print(f"  {item['file']} {item['path']}: {old} 没有同名文件")


if __name__ == "__main__":
    raise SystemExit(main())
