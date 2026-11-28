"""精度体检：只读工程数据，检查"边界覆盖 / 字幕切句 / 素材片"是否符合 2026-11-14 口径。

用法：
    .venv\\Scripts\\python.exe scripts\\audit_precision.py                # 全部工程
    .venv\\Scripts\\python.exe scripts\\audit_precision.py prj_xxx        # 指定工程
    .venv\\Scripts\\python.exe scripts\\audit_precision.py --json out.json

这是给验收用的只读脚本，不调模型、不改工程；有问题只报告，不修。
"""

import argparse
import json
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent / "workspace"
PROJECTS = WORKSPACE / "projects"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _timeline(project: dict) -> dict:
    return project.get("timeline") or project


def _detection_blocks(project_dir: Path, project: dict) -> list[tuple[int, int]]:
    """从 manifest 指到的检测缓存里读"原片连续空镜块"。读不到就返回空。"""
    manifest = project_dir / "manifest.json"
    if not manifest.is_file():
        return []
    files = ((_load(manifest).get("caches") or {}).get("files") or [])
    for name in files:
        if not str(name).startswith("detection_cache/"):
            continue
        path = WORKSPACE / name
        if not path.is_file():
            continue
        detection = (_load(path).get("detection") or {})
        return [(int(item["start_frame"]), int(item["end_frame"]))
                for item in detection.get("replaceable") or []]
    return []


def _brolls(timeline: dict) -> list[dict]:
    return [dict(item) for item in timeline.get("brolls") or []]


def _lines(timeline: dict) -> list[dict]:
    return [dict(item) for item in ((timeline.get("subtitles") or {}).get("lines") or [])]


def _merge_blocks(brolls: list[dict]) -> list[tuple[int, int]]:
    """首尾相接的 broll 合并成块（字幕按块连续烧，不按素材片）。"""
    ranges = sorted((int(item.get("start_frame", 0)), int(item.get("end_frame", 0)))
                    for item in brolls if int(item.get("end_frame", 0)) > int(item.get("start_frame", 0)))
    merged: list[tuple[int, int]] = []
    for start, end in ranges:
        if merged and merged[-1][1] == start:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def _coverage(blocks: list[tuple[int, int]], brolls: list[dict]) -> dict:
    """检测块 vs 实际 brolls：有没有缝、多盖、少盖。"""
    if not blocks:
        return {"checked": False}
    def union(ranges):
        merged: list[tuple[int, int]] = []
        for start, end in sorted(ranges):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        return merged
    want = union(blocks)
    got = union([(int(item.get("start_frame", 0)), int(item.get("end_frame", 0)))
                 for item in brolls])
    return {"checked": True, "want": want, "got": got, "exact": want == got}


def _subtitle_checks(blocks: list[tuple[int, int]], lines: list[dict]) -> dict:
    problems = []
    for line in lines:
        start, end = int(line.get("start_frame", 0)), int(line.get("end_frame", 0))
        if end <= start:
            problems.append(f"{start}-{end} 长度<=0")
        if not any(lo <= start and end <= hi for lo, hi in blocks):
            problems.append(f"{start}-{end} 不在空镜块内")
    texts = [str(line.get("text") or "").strip() for line in lines]
    duplicates = sum(1 for index in range(1, len(texts))
                     if texts[index] and texts[index] == texts[index - 1])
    short = [line for line in lines
             if int(line.get("end_frame", 0)) - int(line.get("start_frame", 0)) < 6]
    return {"lines": len(lines), "problems": problems,
            "adjacent_same": duplicates, "under_6_frames": len(short)}


def _piece_checks(brolls: list[dict]) -> dict:
    durations = [(int(item.get("end_frame", 0)) - int(item.get("start_frame", 0)))
                 for item in brolls]
    src_in = [int((item.get("asset") or {}).get("src_in_frame", 0) or 0) for item in brolls]
    assets = [str((item.get("asset") or {}).get("asset_id", "")) for item in brolls]
    return {
        "pieces": len(brolls),
        "under_2s": sum(1 for frames in durations if frames < 48),
        "min_frames": min(durations) if durations else 0,
        "max_frames": max(durations) if durations else 0,
        "from_head": sum(1 for value in src_in if value == 0),
        "reused_assets": len(assets) - len(set(assets)),
    }


def _blocks_of_project(project_dir: Path, project: dict, timeline: dict) -> list[tuple[int, int]]:
    """优先用检测块；没有检测缓存就退回 brolls 合并块（字幕仍要落在里面）。"""
    blocks = _detection_blocks(project_dir, project)
    return blocks or _merge_blocks(_brolls(timeline))


def _audit_project(project_id: str) -> dict:
    project_dir = PROJECTS / project_id
    project = _load(project_dir / "project.json")
    timeline = _timeline(project)
    blocks = _blocks_of_project(project_dir, project, timeline)
    brolls = _brolls(timeline)
    lines = _lines(timeline)
    return {
        "project": project_id,
        "fps": timeline.get("fps"),
        "duration_frames": timeline.get("duration_frames"),
        "blocks": blocks,
        "coverage": _coverage(blocks, brolls) if brolls else {"checked": False},
        "subtitles": _subtitle_checks(blocks, lines) if blocks else {"lines": len(lines)},
        "pieces": _piece_checks(brolls) if brolls else {"pieces": 0},
    }


def _project_ids(args: list[str]) -> list[str]:
    if args:
        return args
    return sorted(path.name for path in PROJECTS.iterdir() if path.is_dir())


def _print(report: list[dict]) -> None:
    for item in report:
        coverage = item["coverage"]
        pieces = item["pieces"]
        subs = item["subtitles"]
        print(f"\n== {item['project']}  fps={item['fps']}  {item['duration_frames']} 帧")
        if coverage.get("checked"):
            print(f"  覆盖: {'准' if coverage['exact'] else '不准'} "
                  f"块={coverage['want']}")
            if not coverage["exact"]:
                print(f"  实际: {coverage['got']}")
        else:
            print("  覆盖: 未检查（没有检测缓存/没有 brolls）")
        if subs.get("lines"):
            print(f"  字幕: {subs['lines']} 行, 相邻同文 {subs.get('adjacent_same', 0)}, "
                  f"<6帧 {subs.get('under_6_frames', 0)}, 越界 {len(subs.get('problems') or [])}")
        if pieces.get("pieces"):
            print(f"  素材片: {pieces['pieces']} 条, {pieces['min_frames']}~{pieces['max_frames']} 帧, "
                  f"<2秒 {pieces['under_2s']}, 从头部 {pieces['from_head']}, 重复素材 {pieces['reused_assets']}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("projects", nargs="*")
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    ids = _project_ids(args.projects)
    report = [_audit_project(project_id) for project_id in ids
              if (PROJECTS / project_id / "project.json").is_file()]
    _print(report)
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        print(f"\n已写 {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
