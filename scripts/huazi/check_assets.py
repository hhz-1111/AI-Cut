"""打包/部署前检查：花字样式表引用的贴图素材在不在。

为什么要有这个：贴图是剪映效果包里的素材，**不进 git**（整个 workspace/ 被忽略）。
如果安装包是从 git clone 构建的，这三张 PNG 会丢，花字不会崩，但裂纹/光斑会静默消失——
看着"差不多"实际不对。打包前跑一遍这条命令确认。

用法：
    .venv\\Scripts\\python.exe scripts\\huazi\\check_assets.py
    .venv\\Scripts\\python.exe scripts\\huazi\\check_assets.py --root D:\\安装目录
（默认贴图根目录 = workspace/assets/jianying_textures，可用 --root 或环境变量 CUT_TEXTURE_ROOT 指定）
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config/huazi_styles.json"
DEFAULT_TEXTURE_ROOT = ROOT / "workspace/assets/jianying_textures"
REQUIRED_FONTS = ("SourceHanSansCN-Heavy.otf",)


def texture_root(argv: list[str]) -> Path:
    if "--root" in argv:
        return Path(argv[argv.index("--root") + 1]).resolve()
    return Path(os.environ.get("CUT_TEXTURE_ROOT") or DEFAULT_TEXTURE_ROOT)


def referenced_textures(config: Path) -> list[tuple[str, str]]:
    """[(样式 id, 贴图相对路径)]，按样式表里的引用去重。"""
    data = json.loads(config.read_text(encoding="utf-8"))
    items = []
    for style in data.get("styles") or []:
        for layer in (style.get("sdf") or {}).get("layers") or []:
            texture = layer.get("texture")
            if texture:
                items.append((style["id"], texture))
    return sorted(set(items))


def main(argv: list[str]) -> int:
    if not CONFIG.is_file():
        print(f"找不到样式表：{CONFIG}")
        return 1
    root = texture_root(argv)
    print(f"贴图根目录：{root}")
    missing = []
    for style_id, texture in referenced_textures(CONFIG):
        target = root / texture
        state = "有" if target.is_file() else "缺"
        if not target.is_file():
            missing.append((style_id, texture))
        print(f"  [{state}] {style_id:12s} {texture}")
    fonts_dir = ROOT / "assets" / "fonts"
    for font in REQUIRED_FONTS:
        target = fonts_dir / font
        if not target.is_file():
            missing.append(("字体", font))
        print(f"  [{'有' if target.is_file() else '缺'}] 字体 {font}")
    if not missing:
        print("\n检查通过：样式表引用的素材都在。")
        return 0
    print("\n缺这些素材：")
    for owner, name in missing:
        print(f"  - {owner}: {name}")
    print("\n补救办法（二选一）：")
    print("  1) 把上面缺的 PNG 放进贴图根目录（打包时从这台机器一起带上）；")
    print("  2) 本机装了剪映的话，跑 "
          "scripts/huazi/build_style_config.py --write 从剪映缓存重新提取。")
    print("注意：缺贴图不会崩，但那几套花字会少掉裂纹/光斑，和剪映原版不一样。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
