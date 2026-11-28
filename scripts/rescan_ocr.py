"""显式补扫某条工程的 OCR 字幕（密集抽帧），可选写回脚本缓存并重建字幕。

跑法（默认只看会改什么，不写盘；--apply 才写）：
    .venv\\Scripts\\python.exe scripts\\rescan_ocr.py --project prj_3b8956ba46c4
    .venv\\Scripts\\python.exe scripts\\rescan_ocr.py --project prj_3b8956ba46c4 --apply --subtitles

只扫检测缓存里的空镜覆盖区间（也可 --ranges 84-656 显式指定源片帧范围）；
默认步长 12 帧、最多 40 个请求（3 帧/请求），可用 --step/--max-requests 调。
默认不跑任何片子 —— 这是显式入口，不是分析流程的一部分。
"""

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.api.script_rescan import rescan_project_scripts  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.media import FFprobeMediaProbe, FileLibraryFactory  # noqa: E402
from server.infra.project import FileProjectRepository  # noqa: E402
from server.infra.settings import LocalSettings  # noqa: E402
from server.infra.video import vision  # noqa: E402


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="OCR 密集补扫（显式触发）")
    parser.add_argument("--project", required=True, help="工程 id（prj_…）")
    parser.add_argument("--ranges", default="", help="源片帧范围，如 84-656,700-900；默认取空镜区间")
    parser.add_argument("--step", type=int, default=0, help="采样步长（帧），默认 12")
    parser.add_argument("--max-requests", type=int, default=0, help="请求数上限，默认 40")
    parser.add_argument("--apply", action="store_true", help="写回脚本缓存（默认只看）")
    parser.add_argument("--subtitles", action="store_true", help="写回后用新文案重建工程字幕")
    parser.add_argument("--suspect-only", action="store_true",
                        help="只扫旧文案完全没盖住的缺口（便宜的钩子；错字要靠整段扫）")
    return parser.parse_args(argv)


def ranges_of(text: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for part in str(text or "").split(","):
        part = part.strip()
        if not part:
            continue
        start, _, end = part.partition("-")
        out.append((int(start), int(end)))
    return out


def state_of(config: AppConfig) -> SimpleNamespace:
    """只装补扫要用的那几件东西：不启动队列/渲染/数字人，也不碰服务端口。"""
    return SimpleNamespace(
        config=config,
        repository=FileProjectRepository(config.projects_dir),
        library_factory=FileLibraryFactory(config.library_dir),
        probe=FFprobeMediaProbe(),
        detection_cache={},
    )


def configure_vision(config: AppConfig) -> str:
    """按设置页里的 provider/key 装配；缓存版本按当前模型算，必须先装配再读缓存。"""
    local = LocalSettings(config.workspace_dir / "settings.json")
    provider = local.llm_provider()
    key = local.llm_key(provider) or config.vision_api_key
    vision.configure_provider(provider, key)
    if not key:
        raise SystemExit("没配模型 key（设置页或环境变量），补扫跑不了")
    return provider


def main(argv=None) -> int:
    args = parse_args(argv)
    config = AppConfig.load(ROOT)
    provider = configure_vision(config)
    print(f"模型服务：{provider} / {vision.current_model()}")

    summary = rescan_project_scripts(
        state_of(config), args.project,
        ranges=ranges_of(args.ranges) or None,
        step_frames=args.step or None,
        max_requests=args.max_requests or None,
        write=args.apply, rebuild_subtitles=args.subtitles or args.apply,
        suspect_only=args.suspect_only)
    print("补扫摘要：", json.dumps(
        {key: value for key, value in summary.items()
         if key not in ("repaired", "added", "subtitle_lines")},
        ensure_ascii=False, indent=2))
    for row in summary["repaired"]:
        print(f"  修：{row['start_frame']}-{row['end_frame']} -> {row['text']}")
    for row in summary["added"]:
        print(f"  补：{row['start_frame']}-{row['end_frame']} {row['text']}")
    if summary["subtitle_lines"]:
        print(f"重建字幕 {len(summary['subtitle_lines'])} 行；"
              f"版本 {summary.get('version')}")
        for line in summary["subtitle_lines"]:
            print(f"  字幕 {line['start']}-{line['end']} {line['text']}")
    if summary["warnings"]:
        print("提醒：", "；".join(summary["warnings"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
