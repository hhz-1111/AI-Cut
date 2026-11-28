"""anim_parity 的参考片准备：抽帧缓存、定格校验、文字层、时间映射拟合。

时间映射是**这条参考片的事实**，不是普适公式，所以写死在这里并注明出处：
  · 金粉 01031：动画 ref 帧 0..45，progress = f/45；46..89 定格（docs/GOLDEN_01031.md）。
  · 冰雪 01023：动画 ref 帧 0..90，progress = f/90；91..118 定格；**119 是参考片末帧
    异常/回环残留，排除不参与统计**。
    注意：`docs/UPGRADE_REFERENCE_EFFECTS.md` 的 `(f-3)/87` 不适用于这条 01023 片
    （那条是另一版导出/剪辑；本工具用 01023 自己拟合出来的端点）。

参考帧抽出来缓存在 `workspace/reports/anim_parity/<effect>/ref/`，重跑不再解码。
"""

import json
import os
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

from golden_01031_ref import (HOLD_EPS, extract, ffmpeg_path, probe, read_frame,
                              read_rgba, write_image, write_rgb, write_rgba)

DEFAULT_GOLD_REF = os.environ.get(
    "CUT_PARITY_GOLD_REF", r"D:\外快\01031\金粉黑底白字.mp4")
DEFAULT_SNOW_REF = os.environ.get(
    "CUT_PARITY_SNOW_REF", r"D:\外快\01023\冰雪飘落.mp4")

#: 两个参考片的时间映射（帧号 → 生产 progress）；见文件头注释
MAPS = {
    "gold": {"start": 0, "span": 45, "hold_start": 46, "hold_end": 89,
             "excluded": [], "note": "01031：动画 0..45，p=f/45；46..89 定格"},
    "snow": {"start": 0, "span": 90, "hold_start": 91, "hold_end": 118,
             "excluded": [119],
             "note": "01023：动画 0..90，p=f/90；91..118 定格；f119 末帧异常排除"},
}

#: 参考文字层：取定格段均值（那时特效已归零，只剩白字）的 alpha
TEXT_THRESHOLD = 0.5


def load_reference(effect: str, video: Path, cache_dir: Path,
                   force: bool = False) -> dict:
    """读参考片：缓存 meta + 逐帧 PNG；返回帧路径/定格段/文字层/时间映射。"""
    video = Path(video)
    meta_path = cache_dir / "meta.json"
    frames_dir = cache_dir / "ref"
    if meta_path.is_file() and not force:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        paths = [frames_dir / name for name in meta["frames"]]
        if paths and all(path.is_file() for path in paths):
            return _with_frames(meta, paths)
    cache_dir.mkdir(parents=True, exist_ok=True)
    spec = probe(video)
    paths = extract(video, frames_dir)
    mapping = dict(MAPS[effect])
    if spec["frame_count"] and spec["frame_count"] != len(paths):
        raise RuntimeError(f"参考片抽帧数不对：{len(paths)} != {spec['frame_count']}")
    diffs = _frame_diffs(paths)
    hold = _hold_check(paths, mapping, diffs)
    text = text_layer(paths, hold["start"], hold["end"])
    meta = {
        "effect": effect, "video": str(video),
        "canvas": [spec["width"], spec["height"]], "fps": str(spec["fps"]),
        "frame_count": len(paths), "frames": [path.name for path in paths],
        "map": mapping, "hold": hold,
        "hold_text_box": _box(text[:, :, 3]),
        "hold_text": "hold_text.png",
    }
    write_rgba(cache_dir / "hold_text.png", text)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1),
                         encoding="utf-8")
    return _with_frames(meta, paths)


def _with_frames(meta: dict, paths: list[Path]) -> dict:
    meta = dict(meta)
    meta["paths"] = paths
    meta["canvas"] = tuple(meta["canvas"])
    meta["fps"] = Fraction(meta["fps"])
    return meta


def _frame_diffs(paths: list[Path]) -> list[float]:
    """相邻帧平均绝对差（0~1）。定格帧之间只剩 H.264 噪点（≤1e-4 量级）。"""
    diffs, previous = [], None
    for path in paths:
        current = read_frame(path)
        diffs.append(0.0 if previous is None else
                     float(np.abs(current - previous).mean()))
        previous = current
    return diffs


def _hold_check(paths: list[Path], mapping: dict, diffs: list[float]) -> dict:
    """验证写死的定格段：段内两两差要接近 0，并确认段边界真的静止。"""
    start, end = mapping["hold_start"], mapping["hold_end"]
    inside = diffs[start + 1:end + 1]
    max_inside = max(inside) if inside else 0.0
    before = diffs[start] if start < len(diffs) else 0.0
    excluded = mapping.get("excluded") or []
    return {"start": start, "end": end, "excluded": excluded,
            "inside_max_diff": round(max_inside, 6),
            "inside_mean_diff": round(float(np.mean(inside)), 6) if inside else 0.0,
            "enter_diff": round(before, 6),
            "static": bool(max_inside <= max(HOLD_EPS * 2, 1.0 / 255.0))}


def text_layer(paths: list[Path], start: int, end: int) -> np.ndarray:
    """定格段均值当参考文字层（白字 + alpha），顺手压掉 H.264 噪点。"""
    total = None
    for path in paths[start:end + 1]:
        gray = read_frame(path).mean(axis=2)
        total = gray if total is None else total + gray
    if total is None:
        raise RuntimeError("参考片没有定格帧，取不出文字层")
    alpha = np.clip(total / float(end - start + 1), 0.0, 1.0)
    return np.dstack([np.ones_like(alpha)] * 3 + [alpha])


def _box(alpha: np.ndarray) -> list[int] | None:
    ys, xs = np.where(alpha > TEXT_THRESHOLD)
    if len(ys) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def calibrate_style(engine, canvas: tuple[int, int], target_box,
                    text: str, font: str = "特黑体",
                    width_scale: float = 1.08):
    """把我们的 libass 文字层对到参考片墨迹框上（字号迭代、中心对齐）。

    和 golden 的标定同一个做法：不同字体度量不同，不写死字号。
    """
    from server.domain.subtitle.metrics import REFERENCE_HEIGHT
    from server.domain.subtitle.style import SubtitleStyle

    factor = canvas[1] / REFERENCE_HEIGHT
    target_h = target_box[3] - target_box[1]
    center_x = (target_box[0] + target_box[2]) / 2.0
    center_y = (target_box[1] + target_box[3]) / 2.0
    size, x, y = target_h / factor, center_x / factor, center_y / factor
    for _ in range(3):
        style = SubtitleStyle(font=font, size=size, x=x, y=y,
                              width_scale=width_scale)
        image = engine.whole_line(text, style, canvas)
        if image is None:
            raise RuntimeError(f"字体「{font}」画不出「{text}」，看 fonts 目录")
        box = _box(image[:, :, 3])
        if box is None:
            raise RuntimeError(f"字体「{font}」画出的「{text}」是空的")
        size *= target_h / (box[3] - box[1])
        x += (center_x - (box[0] + box[2]) / 2.0) / factor
        y += (center_y - (box[1] + box[3]) / 2.0) / factor
    style = SubtitleStyle(font=font, size=size, x=x, y=y, width_scale=width_scale)
    image = engine.whole_line(text, style, canvas)
    return style, image


def downsample(rgb: np.ndarray, factor: int = 4) -> np.ndarray:
    """整块取均值降采样：映射拟合/时间对齐用，别拿全分辨率反复算。"""
    height, width = rgb.shape[:2]
    height, width = height - height % factor, width - width % factor
    channels = rgb.shape[2]
    blocks = rgb[:height, :width].reshape(height // factor, factor,
                                          width // factor, factor, channels)
    return blocks.mean(axis=(1, 3))


def fit_mapping(ref_small, grid_progresses, grid_small, mapping: dict) -> dict:
    """在写死映射附近搜 a/b，验证线性时间映射；报告拟合值与残差。

    p = (f - a) / b，只对动画段采样帧求误差（定格段对拟合没信息量）。
    """
    best = None
    residuals = []
    for a in np.arange(mapping["start"] - 3.0, mapping["start"] + 4.01, 0.5):
        for b in np.arange(mapping["span"] - 4.0, mapping["span"] + 3.01, 0.5):
            if b <= 0:
                continue
            score, worst = 0.0, 0.0
            count = 0
            for frame in range(5, mapping["start"] + mapping["span"] + 1, 2):
                p = (frame - a) / b
                if p < 0.0 or p > 1.0:
                    continue   # 越界候选直接不算，否则 worst 会被假 255 污染
                index = int(round(p * (len(grid_progresses) - 1)))
                diff = float(np.abs(ref_small[frame] - grid_small[index]).mean())
                score += diff
                worst = max(worst, diff)
                count += 1
            mean = score / max(count, 1)
            residuals.append((mean, worst, float(a), float(b)))
            if best is None or mean < best[0]:
                best = (mean, worst, float(a), float(b))
    residuals.sort()
    mean, worst, a, b = best
    chosen_span = float(mapping["span"]) - float(mapping["start"])
    chosen = abs(a - mapping["start"]) < 0.75 and abs(b - chosen_span) < 1.0
    return {"fit_a": a, "fit_b": b, "fit_mean_diff": round(mean * 255.0, 3),
            "fit_worst_diff": round(worst * 255.0, 3),
            "chosen": {"start": mapping["start"], "span": mapping["span"]},
            "chosen_matches_fit": bool(chosen),
            "chosen_note": "最终用端点法：f0=黑、f90=刚播完、f91 起定格；"
                           "拟合只用来验证线性/给残差",
            "candidates": [[round(x[0] * 255.0, 3), round(x[1] * 255.0, 3),
                            x[2], x[3]] for x in residuals[:5]]}
