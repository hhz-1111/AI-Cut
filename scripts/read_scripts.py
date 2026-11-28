"""把样片的画面字幕读成口播文案，落盘缓存。

跑法：
    $env:MIMO_API_KEY = "sk-..."
    .venv\\Scripts\\python.exe scripts\\read_scripts.py            # 只读没缓存的
    .venv\\Scripts\\python.exe scripts\\read_scripts.py --force    # 全部重读
    .venv\\Scripts\\python.exe scripts\\read_scripts.py v01 v05    # 只读指定几条

输出 workspace/video_scripts.json。
一条 60 秒的片子约 45 个采样点、15 次调用；跑满 9 条约十几分钟。
**已经有缓存的不再读** —— 重复烧钱是这个功能最容易犯的错。
"""

import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.config import AppConfig  # noqa: E402
from server.infra.video.script_reader import (  # noqa: E402
    CACHE_NAME,
    BatchReader,
    ScriptRun,
    mimo_batch_reader,
    read_scripts,
)

SAMPLES = ROOT / "workspace" / "samples.json"


def targets(config, only: list[str]) -> dict[str, Path]:
    """要读哪几条片子：samples.json 里登记的样片，文件在素材库里。"""
    listed = json.loads(SAMPLES.read_text(encoding="utf-8"))["samples"]
    return {item["asset_id"]: config.library_dir / f"{item['asset_id']}.mp4"
            for item in listed if not only or item["id"] in only}


def loud_reader(key: str) -> BatchReader:
    """读一批报一批 —— 整轮十几分钟，不报进度会以为它卡死了。"""
    read = mimo_batch_reader(key)
    counter = itertools.count(1)

    def loud(frames: list[bytes], times: list[float]) -> list[dict]:
        print(f"  [{next(counter):3d}] {len(frames)} 张  t={times[0]:6.1f}s 起", flush=True)
        return read(frames, times)

    return loud


def report(run: ScriptRun, cache: Path) -> None:
    print(f"\n文案 {len(run.scripts)} 条，这轮新读了 {run.asked} 条")
    if run.skipped:
        print(f"  跳过 {len(run.skipped)} 条（一条字幕都没读到）：{'、'.join(run.skipped)}")

    for asset_id, script in run.scripts.items():
        spoken = script.spoken
        total = sum(item.frames for item in script.captions)
        print(f"\n[{asset_id}] 字幕 {len(script.captions)} 段（共 {total / 30:.1f} 秒，"
              f"平均 {total / max(len(script.captions), 1) / 30:.2f} 秒一段）｜ "
              f"有字 {sum(1 for item in script.captions if item.text)} 段 ｜ "
              f"合并后 {len(spoken)} 句 / {sum(len(line) for line in spoken)} 字")
        print(f"    {'，'.join(spoken)[:150]}")

    print(f"\n落盘：{cache}")


def main(argv: list[str]) -> int:
    config = AppConfig.load(ROOT)
    only = [item for item in argv if not item.startswith("-")]
    videos = targets(config, only)
    print(f"要读 {len(videos)} 条：{'、'.join(videos)}")

    if not config.has_vision_key():
        print("没有 MIMO_API_KEY，跑不了。先设环境变量（key 不要写进任何文件）")
        return 1

    run = read_scripts(videos, config.library_dir.parent / CACHE_NAME,
                       key=config.vision_api_key, force="--force" in argv,
                       reader=loud_reader(config.vision_api_key))
    report(run, config.library_dir.parent / CACHE_NAME)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
