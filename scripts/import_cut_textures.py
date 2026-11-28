"""把剪映缓存里的粒子序列帧拷到本机素材目录（不进仓库、不随包分发）。

为什么单独一个脚本：
    · 剪映的粒子序列是 PNG 序列（金粉 213 帧、冰雪 90 帧），可以直接当贴图用；
    · 但它们是剪映的版权素材，**只能本机自用**，不能提交到仓库、不能发给别人；
    · 所以仓库里只有这个"导入脚本"，图片放在 `workspace/assets/jianying_textures/`
      （`/workspace/` 已在 .gitignore 里）。

用法：
    .venv\\Scripts\\python.exe scripts\\import_cut_textures.py
    .venv\\Scripts\\python.exe scripts\\import_cut_textures.py --root D:\\CutTextures
"""

import argparse
import shutil
import sys
from pathlib import Path

#: 剪映资源 id → 我们这边的素材名（从草稿的 material_animations 里读出来的）
SOURCES = {
    "gold": ("7330561002922054196", "seq/LZ", "LZ_%05d.png"),
    "snow": ("7314291622525538843", "seq", "LZ_%05d.png"),
}
JIANYING_CACHE = Path.home() / "AppData/Local/JianyingPro/User Data/Cache/effect"
DEFAULT_ROOT = Path("workspace/assets/jianying_textures")


def _cache_dirs(resource_id: str) -> list[Path]:
    base = JIANYING_CACHE / resource_id
    if not base.is_dir():
        return []
    return [child for child in base.iterdir() if child.is_dir()]


def copy_sequence(resource_id: str, subdir: str, pattern: str, target: Path) -> int:
    """把一个序列目录里的 PNG 拷到 target；返回拷了几张。"""
    for base in _cache_dirs(resource_id):
        source = base / subdir
        if not source.is_dir():
            continue
        frames = sorted(source.glob("*.png"))
        if not frames:
            continue
        target.mkdir(parents=True, exist_ok=True)
        for item in target.glob("*"):
            if item.is_file():
                item.unlink()
        for index, frame in enumerate(frames):
            dest = target / (pattern % index)
            shutil.copy2(frame, dest)
        return len(frames)
    return 0


def slice_sequence(source: Path, target: Path, start: int, end: int) -> int:
    """截取序列的一段（冰雪的粒子段在后面，前面是遮罩光团，不能当粒子用）。"""
    frames = sorted(source.glob("*.png"))[start:end]
    if not frames:
        return 0
    target.mkdir(parents=True, exist_ok=True)
    for item in target.glob("*"):
        if item.is_file():
            item.unlink()
    for index, frame in enumerate(frames):
        shutil.copy2(frame, target / (f"LZ_{index:05d}.png"))
    return len(frames)


def main() -> int:
    parser = argparse.ArgumentParser(description="导入剪映粒子序列帧（仅本机自用）")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="素材输出目录")
    args = parser.parse_args()
    root = Path(args.root)
    if not JIANYING_CACHE.is_dir():
        print(f"找不到剪映缓存目录：{JIANYING_CACHE}")
        return 1
    total = 0
    for name, (resource_id, subdir, pattern) in SOURCES.items():
        count = copy_sequence(resource_id, subdir, pattern, root / name)
        print(f"{name}: {count} 帧 → {root / name}")
        total += count
    specks = slice_sequence(root / "snow", root / "snow_specks", 28, 84)
    print(f"snow_specks: {specks} 帧（冰雪的粒子段）→ {root / 'snow_specks'}")
    if total == 0:
        print("一帧都没拷到：确认剪映里下载过这些动画（资源 id 见脚本顶部）。")
        return 1
    print("\n注意：这些是剪映的版权素材，只能本机自用；不要提交仓库、不要随安装包分发。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
