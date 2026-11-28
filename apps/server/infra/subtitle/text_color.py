"""字幕量的颜色统计：候选字色、颜色掩码、颜色距离。

单独一层的理由：这一层只跟像素颜色有关，不关心字在哪、是不是一行；
`text_mask.py` 拿它找字，`reference_render.py` 拿它量参考帧，两边共用同一套口径。
"""

import numpy as np


def dominant_color(pixels: np.ndarray, step: int = 16) -> tuple[int, int, int]:
    """出现最多的颜色。用来估"背景色"和"描边色"。"""
    colors, _counts = histogram(pixels, step)
    return mean_of_bin(pixels, int(colors[0]), step)


def color_candidates(band: np.ndarray, options) -> list[tuple[int, int, int]]:
    """候选字色：直方图里出现次数靠前的那些颜色。"""
    colors, counts = histogram(band, options.color_step)
    limit = min(len(colors), options.color_candidates)
    return [mean_of_bin(band, int(colors[index]), options.color_step)
            for index in range(limit)
            if counts[index] >= options.min_color_pixels]


def color_mask(pixels: np.ndarray, color, tolerance: int) -> np.ndarray:
    """跟目标颜色足够接近的像素。用最大通道差，比欧氏距离宽容一点。"""
    diff = np.abs(pixels.astype(np.int16) - np.asarray(color, dtype=np.int16))
    return diff.max(axis=2) <= tolerance


def distance_map(pixels: np.ndarray, color) -> np.ndarray:
    """每个像素到目标颜色的欧氏距离（一维数组或图都行）。"""
    diff = pixels.astype(np.int32) - np.asarray(color, dtype=np.int32)
    return np.sqrt((diff * diff).sum(axis=-1))


def image_distance(first, second) -> float:
    one = np.asarray(first, dtype=np.float32)
    two = np.asarray(second, dtype=np.float32)
    return float(np.sqrt(((one - two) ** 2).sum()))


def luminance(color) -> float:
    return (0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]) / 255.0


def hex_color(color) -> str:
    return "#%02X%02X%02X" % tuple(int(v) for v in color)


def rgb_of(color: str) -> tuple[int, int, int]:
    """\"#RRGGBB\" → (R, G, B)；写坏的给白色（量测里当"不知道"，不当错误）。"""
    text = str(color or "").lstrip("#")
    if len(text) != 6:
        return (255, 255, 255)
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def histogram(pixels: np.ndarray, step: int):
    """颜色直方图，按出现次数从多到少排。第一项就是主色。"""
    colors, counts = np.unique(_quantize(pixels, step).ravel(), return_counts=True)
    order = np.argsort(-counts)
    return colors[order], counts[order]


def mean_of_bin(pixels: np.ndarray, key: int, step: int) -> tuple[int, int, int]:
    chosen = _quantize(pixels, step) == key
    values = pixels[chosen].astype(np.int32)
    return tuple(int(round(v)) for v in values.mean(axis=0))


def _quantize(pixels: np.ndarray, step: int) -> np.ndarray:
    step = max(int(step), 1)
    rgb = pixels.astype(np.int32)
    return ((rgb[..., 0] // step) << 16) | ((rgb[..., 1] // step) << 8) | (rgb[..., 2] // step)
