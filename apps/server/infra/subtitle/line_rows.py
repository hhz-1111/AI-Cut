"""逐行量测的"抽哪帧、挑哪帧"：与具体怎么量像素无关。

从 line_measure 拆出来（那边塞进去会超 300 行）：这里只决定每条字幕抽哪几帧、
并行量完之后挑"显示完全、离中间最近"的那一帧。

行与行互不依赖，像素分析是纯 CPU（一行一帧几十毫秒），126 帧串行要 40 秒，
4 路并发能压到十几秒；返回顺序仍是字幕顺序。
"""

from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import text_mask
from .style_measure import _measure_one, _usable

#: 逐行量测的像素分析并发几路。
MEASURE_WORKERS = 4


def stable_targets(samples, options) -> list[dict]:
    """每条 caption 抽多帧（字幕动画/淡入淡出时只有尾部是显示完全的）。"""
    targets: list[dict] = []
    for item in _usable(samples, options, limit=options.line_sample_limit):
        frames = probe_frames(item["start_frame"], item["end_frame"], options)
        if len(frames) >= 2:
            targets.append({**item, "probe_frames": frames})
    return targets


def probe_frames(start: int, end: int, options) -> list[int]:
    """按比例抽帧，夹在 end-2 之内；短 caption 也至少凑两帧。"""
    span = max(end - start, 1)
    last = max(start, end - 2)
    frames: list[int] = []
    for ratio in options.stable_frame_ratios:
        frame = start + int(round((span - 1) * float(ratio)))
        frame = min(max(frame, start), last)
        if frame not in frames:
            frames.append(frame)
    if len(frames) < 2:
        for candidate in (start, min(start + 1, last), last):
            if candidate not in frames:
                frames.append(candidate)
    return sorted(frames)


def stable_rows(targets: list[dict], frames, canvas, options) -> list[dict]:
    """逐条 caption 量多帧，只保留"连续两帧几乎一样"里的稳定帧。"""
    jobs: list[tuple[dict, list]] = []
    cursor = 0
    for target in targets:
        probes = target["probe_frames"]
        jobs.append((target, frames[cursor:cursor + len(probes)]))
        cursor += len(probes)

    workers = max(1, min(MEASURE_WORKERS, len(jobs)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        chosen = list(pool.map(
            lambda job: _stable_of_target(job[0], job[1], canvas, options), jobs))
    return [row for row in chosen if row is not None]


def _stable_of_target(target: dict, images, canvas, options):
    """量一行：多帧各算一次，再挑"显示完全"里离中间最近的那帧。"""
    rows = []
    for probe, image in zip(target["probe_frames"], images):
        row = _measure_one(image, target, canvas, options)
        if row is not None:
            row["probe_frame"] = int(probe)
        rows.append(row)
    return stable_of([row for row in rows if row], target, options)


def stable_of(rows: list[dict], target: dict, options):
    """在"显示完全"的帧里挑离字幕中间最近的那帧。

    为什么不是死取最后一帧：原片有的字幕带放大动画，尾巴虽稳定但字号比中间帧
    大一圈，验收和人眼都以中段为准；取稳定帧里最靠近中间的最稳。
    """
    if len(rows) < 2:
        return None
    candidates = [second for first, second in zip(rows, rows[1:])
                  if same_display(first, second, options)]
    if not candidates:
        return None
    middle = (int(target["start_frame"]) + int(target["end_frame"])) // 2
    return min(candidates, key=lambda row: (abs(int(row["probe_frame"]) - middle),
                                            -int(row["probe_frame"])))


def same_display(first: dict, second: dict, options) -> bool:
    """两帧的字高/字宽/字色都接近 → 字幕已经稳定显示（不是动画中间帧）。"""
    height_gap = abs(first["ink_height"] - second["ink_height"]) / max(
        first["ink_height"], second["ink_height"], 1)
    width_gap = abs(first["ink_width"] - second["ink_width"]) / max(
        first["ink_width"], second["ink_width"], 1)
    color_gap = hex_distance(first["color"], second["color"])
    return (height_gap <= options.stable_height_tolerance
            and width_gap <= options.stable_width_tolerance
            and color_gap <= options.stable_color_distance)


def hex_distance(first: str, second: str) -> float:
    """两个颜色字面量的 RGB 距离（用于判断"还是同一行字"）。"""
    if not first or not second:
        return 0.0 if first == second else 999.0
    one = np.asarray(text_mask.rgb_of(first), dtype=np.float32)
    two = np.asarray(text_mask.rgb_of(second), dtype=np.float32)
    return float(np.sqrt(((one - two) ** 2).sum()))
