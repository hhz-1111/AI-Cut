"""描边相关：字周围那圈暗色、以及"深色是描边、里面亮色才是字"的还原。

单独一层是因为这两件事都只在"检测到深色候选"时才用，属于特例逻辑；
混在 `text_mask` 里会让找字的主流程变长。
"""

import numpy as np

from .text_color import luminance
from .text_region import column_runs

#: 深色候选如果是"包住亮字的描边"，就把里面的亮色当填充色 ——
#: 白字压在白色背景上时，白色候选会被背景污染，靠黑描边反而能认出字。
DARK_LUMINANCE = 0.35
INTERIOR_MIN_PIXELS = 40


def grow(mask: np.ndarray, pad: int) -> np.ndarray:
    """把掩码往外扩 pad 圈，用来取字周围那圈描边。"""
    out = mask.copy()
    for _ in range(max(int(pad), 0)):
        shifted = out.copy()
        shifted[1:, :] |= out[:-1, :]
        shifted[:-1, :] |= out[1:, :]
        shifted[:, 1:] |= out[:, :-1]
        shifted[:, :-1] |= out[:, 1:]
        out = shifted
    return out


def promote_outline(band, mask, bbox, start, end, offset, color, options):
    """候选是深色描边时，把被它包住的亮色当成真正的字色。"""
    if luminance(color) > DARK_LUMINANCE:
        return None
    top, bottom, left, right = start, end, bbox[2], bbox[3]
    region = mask[top:bottom + 1, left:right + 1]
    interior = inside_holes(region)
    count = int(interior.sum())
    if count < INTERIOR_MIN_PIXELS:
        return None
    pixels = band[top:bottom + 1, left:right + 1][interior]
    fill = tuple(int(round(value)) for value in pixels.mean(axis=0))
    if luminance(fill) < luminance(color) + 0.25:
        return None

    filled = region | interior
    rows = np.where(filled.any(axis=1))[0]
    cols = np.where(filled.any(axis=0))[0]
    box = (top + int(rows[0]), top + int(rows[-1]),
           left + int(cols[0]), left + int(cols[-1]))
    width = box[3] - box[2] + 1
    if width / band.shape[1] < options.min_width_ratio:
        return None
    return {"color": fill, "outline_color": color,
            "bbox": (box[0] + offset, box[1] + offset, box[2], box[3]),
            "fill_count": count, "runs": column_runs(filled),
            "line_height": box[1] - box[0] + 1,
            "score": 0.9 + options.bright_bonus * luminance(fill)}


def inside_holes(region: np.ndarray) -> np.ndarray:
    """被掩码包住、跟边界不连通的像素（= 字的填充）。"""
    free = ~region
    outside = np.zeros_like(region)
    outside[0, :] = free[0, :]
    outside[-1, :] = free[-1, :]
    outside[:, 0] |= free[:, 0]
    outside[:, -1] |= free[:, -1]
    while True:
        grown = outside.copy()
        grown[1:, :] |= outside[:-1, :]
        grown[:-1, :] |= outside[1:, :]
        grown[:, 1:] |= outside[:, :-1]
        grown[:, :-1] |= outside[:, 1:]
        grown &= free
        if np.array_equal(grown, outside):
            return free & ~outside
        outside = grown
