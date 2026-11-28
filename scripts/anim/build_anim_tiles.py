"""生成字幕动画面板里"整行特效"卡片的预览条（金粉/冰雪真实烘焙，不是旧 CSS 近似）。

为什么用烘焙器出图：面板卡片以前画的是老的 CSS 粒子近似，和出片完全不是一个东西。
这里**直接走生产的 `CpuNumpyRenderer`**（和出片同一套代码/参数表）取 `FRAMES` 帧，
横排成一张条图，前端按帧平移播放。背景透明，卡片用深色底衬着看。

为什么要 `--check`：条图是提交进仓库的静态 PNG，代码/参数改了必须重生成；以前脚本
引用了被重构掉的私有函数，没人发现，卡片一直播 2026-11-03 的旧动画。`--check` 用
现行代码重画一遍和磁盘上的比，不一样就返回非 0。

跑法：
    .venv\\Scripts\\python.exe scripts\\anim\\build_anim_tiles.py            # 只检查
    .venv\\Scripts\\python.exe scripts\\anim\\build_anim_tiles.py --write    # 重写
输出：assets/anim_previews/<effect_id>.png（12 帧 × 120×120 横排）+ 同名 .json 说明。
"""

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
APPS = ROOT / "apps"
if str(APPS) not in sys.path:
    sys.path.insert(0, str(APPS))

from server.domain.render.effect_models import RowEffectSpec  # noqa: E402
from server.domain.subtitle import SubtitleStyle  # noqa: E402
from server.infra.render.effect_assets import EffectAssets  # noqa: E402
from server.infra.render.effect_chars import EffectTextLayers  # noqa: E402
from server.infra.render.effect_cpu import CpuNumpyRenderer  # noqa: E402
from server.infra.render.effect_params import load_effect_catalog  # noqa: E402
from server.infra.render.effect_text import EffectTextRenderer, write_png  # noqa: E402

CANVAS = (240, 160)
CELL = 120
FRAMES = 12
TEXT = "默认文本"
CONFIG = ROOT / "config" / "text_effects.json"
TEXTURES = ROOT / "assets" / "anim_effects"
FONTS = ROOT / "assets" / "fonts"
TARGET = ROOT / "assets" / "anim_previews"


def sample_style() -> SubtitleStyle:
    """240×160 画布上字高 40px（size/x/y 是 1920 基准，换算由 SubtitleStyle 自己缩）。"""
    return SubtitleStyle(size=384.0, x=1440.0, y=960.0, outline_width=0.0)


def make_spec(effect_id: str) -> RowEffectSpec:
    style = sample_style()
    return RowEffectSpec(
        id=f"tile_{effect_id}", effect_id=effect_id, text=TEXT,
        start_frame=0, end_frame=100, anim_frames=FRAMES - 1,
        canvas_w=CANVAS[0], canvas_h=CANVAS[1], style=style,
        x=CANVAS[0] // 2, y=CANVAS[1] // 2, ink_height=32.0)


def to_cell(image: np.ndarray) -> np.ndarray:
    from server.infra.render.effect_math import resize

    height, width = image.shape[:2]
    left = max((width - height) // 2, 0)
    square = image[:, left:left + min(width, height)]
    return resize(square, (CELL, CELL))


def build_strip(preset, renderer: CpuNumpyRenderer) -> np.ndarray:
    """用生产渲染器出 FRAMES 帧（progress 0..1），每帧裁成正方形横排。"""
    spec = make_spec(preset.id)
    frames = list(renderer.frames(preset, spec))
    if len(frames) != FRAMES or any(frame is None for frame in frames):
        raise RuntimeError(f"「{preset.id}」应出 {FRAMES} 帧，实际 {len(frames)} 帧")
    return np.hstack([to_cell(frame) for frame in frames])


def same_as_disk(path: Path, strip: np.ndarray) -> bool:
    """按像素比而不是按字节：PNG 编码器版本不同不应算过期。"""
    if not path.is_file():
        return False
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8),
                         cv2.IMREAD_UNCHANGED)
    if image is None:
        return False
    reference = (np.clip(strip, 0, 1) * 255).astype(np.uint8)
    reference = reference[:, :, [2, 1, 0, 3]]
    return image.shape == reference.shape and np.array_equal(image, reference)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成字幕动画面板预览条")
    parser.add_argument("--write", action="store_true", help="真的写文件")
    parser.add_argument("--check", action="store_true",
                        help="只检查磁盘上的条图是否和现行代码一致")
    args = parser.parse_args(argv)
    catalog = load_effect_catalog(CONFIG)
    assets = EffectAssets(None, TEXTURES)
    renderer = CpuNumpyRenderer(EffectTextLayers(EffectTextRenderer(FONTS)), assets)
    if not renderer.text_layers.renderer.available():
        raise SystemExit("没有 ffmpeg，画不了文字层")
    stale = 0
    for preset_id in catalog.ids():
        preset = catalog.get(preset_id)
        strip = build_strip(preset, renderer)
        target = TARGET / f"{preset_id}.png"
        note = TARGET / f"{preset_id}.json"
        same = same_as_disk(target, strip)
        print(preset_id, "frames", FRAMES, "size", strip.shape[1], "x", strip.shape[0],
              "| 磁盘一致" if same else "| 需要重生成")
        if args.check and not same:
            stale += 1
        if not args.write:
            continue
        TARGET.mkdir(parents=True, exist_ok=True)
        if not write_png(target, strip):
            raise SystemExit(f"写不了 {target}")
        note.write_text(json.dumps(
            {"effect": preset_id, "text": TEXT, "frames": FRAMES,
             "cell": [CELL, CELL], "source": "scripts/anim/build_anim_tiles.py"},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(" wrote", target.relative_to(ROOT))
    return 1 if args.check and stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
