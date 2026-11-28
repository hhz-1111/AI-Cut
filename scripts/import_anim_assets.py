"""把剪映动画效果包里的序列帧拷到本机素材目录（更新素材时用）。

仓库自带一份素材包 `assets/anim_effects/*.zip`（由 `scripts/anim/bundle_effect_assets.py`
生成），**部署到别的机器不需要跑这个脚本**；只有本机装了剪映、想更新序列帧时才跑：
    .venv\\Scripts\\python.exe scripts/import_anim_assets.py
    .venv\\Scripts\\python.exe scripts/anim/bundle_effect_assets.py --write

拷出来的目录（`workspace/` 已 gitignore）：
    workspace/assets/jianying_textures/gold_mask/  WorldsMask_000.png ...（噪声遮罩）
    workspace/assets/jianying_textures/gold/       LZ_00000.png ...（金粉粒子）
    workspace/assets/jianying_textures/snow/       LZ_000.png ...（雪花粒子）

导入后记得重新打素材包（bundle_effect_assets.py --write），否则别的机器拿到的还是旧素材。
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path.home() / "AppData/Local/JianyingPro/User Data/Cache/effect"

#: (效果包 id, 包内子目录, 目标目录名, 文件前缀)。剪映缓存每个包里只有一个 hash 目录。
PACKS = [
    ("7330561002922054196", "seq/WorldsMask", "gold_mask", "WorldsMask_"),
    ("7330561002922054196", "seq/LZ", "gold", "LZ_"),
    ("7314291622525538843", "seq", "snow", "LZ_"),
]

TEXTURE_ROOT = ROOT / "workspace/assets/jianying_textures"


def pack_dir(pack_id: str) -> Path:
    folder = CACHE / pack_id
    hashes = [item for item in folder.iterdir() if item.is_dir()] if folder.is_dir() else []
    if not hashes:
        raise FileNotFoundError(f"剪映缓存里没有效果包 {pack_id}，先在剪映里用一次这个动画")
    return hashes[0]


def import_pack(pack_id: str, sub: str, target_name: str, prefix: str) -> int:
    source = pack_dir(pack_id) / sub
    frames = sorted(item for item in source.glob("*.png") if item.name.startswith(prefix))
    if not frames:
        raise FileNotFoundError(f"效果包 {pack_id} 的 {sub} 里没有 {prefix}*.png")
    target = TEXTURE_ROOT / target_name
    target.mkdir(parents=True, exist_ok=True)
    for frame in frames:
        shutil.copyfile(frame, target / frame.name)
    print(f"{target_name}: {len(frames)} 帧 -> {target}")
    return len(frames)


def main() -> int:
    if not CACHE.is_dir():
        print(f"找不到剪映缓存目录：{CACHE}")
        return 1
    total = 0
    for pack_id, sub, target_name, prefix in PACKS:
        try:
            total += import_pack(pack_id, sub, target_name, prefix)
        except FileNotFoundError as exc:
            print(f"跳过：{exc}")
    if total == 0:
        print("一帧都没导入（本机没有剪映效果包缓存？）")
        return 1
    print(f"完成，共 {total} 帧")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
