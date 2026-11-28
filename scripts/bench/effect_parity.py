"""整行特效黄金帧：生成 CPU 基准帧，并和另一套渲染结果做量化对比。

用法：
  python scripts/bench/effect_parity.py --out .scratch/golden/cpu
  python scripts/bench/effect_parity.py --compare .scratch/golden/cpu .scratch/golden/gpu

指标：
  · mean_abs：RGB 平均绝对误差（0~255），越小越像；
  · alpha_iou：alpha>8 的像素交集/并集，越接近 1 轮廓越一致。
"""

import argparse
import json
import shutil
import sys
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps"))

from server.api import create_app  # noqa: E402
from server.domain.render.effect_models import RowEffectSpec  # noqa: E402
from server.domain.subtitle import SubtitleStyle  # noqa: E402

CANVAS = (360, 640)
FPS = Fraction(30, 1)
CONFIGS = (
    ("snow", "冰雪测试"),
    ("gold", "金粉测试"),
)


def bake_cpu(out: Path) -> dict:
    app = create_app()
    baker = app.state.effect_baker
    if not baker.available():
        raise SystemExit(f"本机特效烘焙不可用：{baker.reason()}")
    baker.cache_dir = out / "cache"
    meta = {}
    for effect, text in CONFIGS:
        spec = RowEffectSpec(
            id=f"parity_{effect}", effect_id=effect, text=text,
            start_frame=0, end_frame=90, anim_frames=3,
            canvas_w=CANVAS[0], canvas_h=CANVAS[1],
            style=SubtitleStyle(size=60.0, x=CANVAS[0] / 2, y=CANVAS[1] * 0.7),
            x=CANVAS[0] // 2, y=CANVAS[1] * 0.7, ink_height=60.0)
        baked = baker.bake(spec, FPS)
        if baked is None:
            raise SystemExit(f"{effect} 烘焙失败")
        folder = out / effect
        folder.mkdir(parents=True, exist_ok=True)
        names = []
        for index in range(baked.frame_count):
            target = folder / f"{index:04d}.png"
            shutil.copyfile(baked.frame_path(index), target)
            names.append(target.name)
        meta[effect] = {"frames": names, "key": baked.key}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    return meta


def compare(left: Path, right: Path) -> dict:
    result = {}
    for effect, _ in CONFIGS:
        a_dir, b_dir = left / effect, right / effect
        if not a_dir.is_dir() or not b_dir.is_dir():
            continue
        diffs, ious = [], []
        for a_path in sorted(a_dir.glob("*.png")):
            b_path = b_dir / a_path.name
            if not b_path.is_file():
                continue
            a = cv2.imread(str(a_path), cv2.IMREAD_UNCHANGED).astype(np.float32)
            b = cv2.imread(str(b_path), cv2.IMREAD_UNCHANGED).astype(np.float32)
            if a.shape != b.shape:
                continue
            diff = np.abs(a[:, :, :3] - b[:, :, :3]).mean()
            diffs.append(float(diff))
            a_mask, b_mask = a[:, :, 3] > 8, b[:, :, 3] > 8
            union = np.logical_or(a_mask, b_mask).sum()
            ious.append(float(np.logical_and(a_mask, b_mask).sum() / union)
                        if union else 1.0)
        if diffs:
            result[effect] = {
                "frames": len(diffs),
                "mean_abs": round(float(np.mean(diffs)), 3),
                "alpha_iou": round(float(np.mean(ious)), 4),
            }
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out")
    parser.add_argument("--compare", nargs=2, metavar=("CPU", "OTHER"))
    args = parser.parse_args()
    if args.out:
        bake_cpu(Path(args.out))
        print(f"CPU 基准帧已写到 {args.out}")
    if args.compare:
        report = compare(Path(args.compare[0]), Path(args.compare[1]))
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
