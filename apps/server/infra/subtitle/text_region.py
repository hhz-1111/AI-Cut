"""字幕几何：包围盒、行/列切分、笔画段。纯 numpy，不碰颜色和样式。

单独一层是因为它被三处用：找字的 `text_mask`、参考渲染 `reference_render`、
逐行量测 `line_measure`；放一起会跟颜色/描边逻辑混成一锅。
"""

import numpy as np


def bounding_box(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    if rows.size == 0 or cols.size == 0:
        return None
    return int(rows[0]), int(rows[-1]), int(cols[0]), int(cols[-1])


def size_ok(bbox, frame_width: int, frame_height: int, options) -> bool:
    """字号按**整帧高度**算，不是按字幕带高度 —— 带高随配置变，口径会漂。"""
    ink_ratio = (bbox[1] - bbox[0] + 1) / max(frame_height, 1)
    width_ratio = (bbox[3] - bbox[2] + 1) / max(frame_width, 1)
    return (options.min_ink_ratio <= ink_ratio <= options.max_ink_ratio
            and width_ratio >= options.min_width_ratio)


def position_ok(bbox, offset: int, frame_height: int, options) -> bool:
    """字幕中心要落在画面下半部（整帧坐标，不带带内偏移的坑）。"""
    center_y = (offset + (bbox[0] + bbox[1]) / 2.0) / max(frame_height, 1)
    return options.min_center_y <= center_y <= options.max_center_y


def dense_axis(counts: np.ndarray, span: int, ratio: float) -> np.ndarray:
    """留下"够密"的行/列。ratio 是门槛占另一维长度的比例。"""
    threshold = max(2, int(round(span * ratio)))
    return np.where(counts >= threshold)[0]


def segment_count(region: np.ndarray) -> int:
    """按列投影切出"字块"个数。字幕至少两个字符，纯色块/图标一般不是。"""
    columns = region.any(axis=0)
    segments, run = 0, 0
    for filled in columns:
        run = run + 1 if filled else 0
        if run == 2:
            segments += 1
    return segments


def column_runs(region: np.ndarray) -> tuple[int, ...]:
    """按列投影把字切成"笔画段"，返回每段宽度（像素）。"""
    columns = region.any(axis=0)
    runs, run = [], 0
    for filled in columns:
        if filled:
            run += 1
        elif run:
            runs.append(run)
            run = 0
    if run:
        runs.append(run)
    return tuple(runs)


def widest_runs(runs, count: int = 3) -> list[int]:
    """取最宽的几段笔画当"字形宽"的代表：细碎段（点、竖钩）不代表字宽。"""
    return sorted(runs, reverse=True)[:max(count, 1)]
