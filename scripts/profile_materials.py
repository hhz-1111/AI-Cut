"""跑一遍空镜素材画像：把素材库里每条素材读懂，落盘缓存。

跑法：
    $env:MIMO_API_KEY = "sk-..."
    .venv\\Scripts\\python.exe scripts\\profile_materials.py           # 只问没缓存的
    .venv\\Scripts\\python.exe scripts\\profile_materials.py --force   # 全部重问

输出 workspace/materials_profile.json。
**已经有缓存的不再问模型** —— 重复烧钱是这个功能最容易犯的错。
同一段素材被复制到两个项目里（实测 15 组）也只问一次：缓存按内容哈希存。
"""

import itertools
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.video.project import is_material  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.media import LocalLibrary  # noqa: E402
from server.infra.video.materials import (  # noqa: E402
    CACHE_NAME,
    MaterialReader,
    ProfileRun,
    mimo_reader,
    profile_library,
)


def loud_reader(key: str) -> MaterialReader:
    """问一条就报一条 —— 整轮要十几分钟，不报进度会以为它卡死了。"""
    read = mimo_reader(key)
    counter = itertools.count(1)

    def loud(path, info) -> dict | None:
        print(f"  [{next(counter):2d}] {path.name}", flush=True)
        return read(path, info)

    return loud


def material_entries(config):
    """只把"登记过的项目分类里的文件"拿去画像。源片、老素材不参与。"""
    library = LocalLibrary.scan(config.library_dir)
    entries = [entry for entry in library.entries()
               if is_material(entry.project, entry.category, config.projects)]
    print(f"素材库：{config.library_dir}（空镜素材 {len(entries)} 条）")
    return entries


def main(argv: list[str]) -> int:
    config = AppConfig.load(ROOT)
    cache = config.library_dir.parent / CACHE_NAME
    entries = material_entries(config)

    if not config.has_vision_key():
        print("没有 MIMO_API_KEY，跑不了。先设环境变量（key 不要写进任何文件）")
        return 1

    run = profile_library(entries, cache, force="--force" in argv,
                          reader=loud_reader(config.vision_api_key),
                          catalog=config.projects)
    report(run, cache)
    return 0


def report(run: ProfileRun, cache: Path) -> None:
    locations: dict[tuple[str, str], int] = {}
    for profile in run.profiles.values():
        key = (profile.project or "(库根)", profile.group or "(源片区)")
        locations[key] = locations.get(key, 0) + 1

    print(f"\n画像 {len(run.profiles)} 条，这轮新问了模型 {run.asked} 条")
    for (project, category), count in sorted(locations.items()):
        print(f"  {project} / {category}: {count} 条")

    if run.skipped:
        print(f"  跳过 {len(run.skipped)} 条（不是视频 / 探测不了）：{'、'.join(run.skipped)}")

    print("\n抽样看看模型读懂没有：")
    for profile in list(run.profiles.values())[:4]:
        print(f"  [{profile.project}/{profile.group}] {profile.filename[:16]}… "
              f"{profile.frames} 帧 {profile.duration_sec:.1f} 秒")
        print(f"      画面：{profile.summary}")
        print(f"      思路：{profile.strategy or '(空)'} ｜ 适合配："
              f"{'、'.join(profile.intents) or '(空)'}")

    print(f"\n落盘：{cache}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
