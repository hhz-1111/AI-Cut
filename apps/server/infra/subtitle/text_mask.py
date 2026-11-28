"""在画面里找字幕：字色、字形包围盒、描边色。

为什么不用 `scripts/measure_style.py` 那套：它每个未知量都重新渲染一遍，
一条片子要几十秒，自动出片等不起。这里只统计一帧的颜色直方图 ——
一条片子的字幕字色高度集中，用颜色就能把字从背景里拎出来。

**纯色/花字的判断不在这里**：单看一帧，"花的背景"和"花字"很难分开。
这里只负责找到最像字幕的那个颜色；到底能不能对齐，等参考渲染出来、
拿"这行字的填充覆盖率"跟参考渲染比过再定（见 style_measure）。
"""

from dataclasses import dataclass

import numpy as np

from .text_color import (
    color_candidates,
    color_mask,
    distance_map,
    dominant_color,
    hex_color,
    image_distance,
    luminance,
    rgb_of,
)
from .text_outline import grow, promote_outline
from .text_region import (
    bounding_box,
    column_runs,
    dense_axis,
    position_ok,
    segment_count,
    size_ok,
    widest_runs,
)

#: 只认比字色暗的像素当描边。剪映的黑边是深色；亮色描边属于少数情况。
OUTLINE_LUM_RATIO = 0.8


@dataclass(frozen=True)
class TextMask:
    """一帧里量到的一行字幕。bbox 是整帧坐标的闭区间 (上, 下, 左, 右)。"""

    color: tuple[int, int, int]
    outline_color: tuple[int, int, int] | None
    bbox: tuple[int, int, int, int]
    fill_count: int
    #: 按列切开后每一段的宽度（笔画段）。最大那几段的宽度就是"字形有多宽"，
    #: 跟字距无关 —— 加字距只会让段与段之间更空，不会把某一段变宽。
    runs: tuple[int, ...]
    score: float
    #: 这行是靠"贴着黑边"筛出来的（白字压白背景时才走这条路）。
    refined: bool = False
    #: 单行墨迹高度。上下两行字幕时 bbox.height 是两行总高，排版只能用单行高。
    line_height: int = 0
    #: 量到的描边厚度（像素）；0 = 没量到。
    outline_width: float = 0.0

    @property
    def height(self) -> int:
        return self.bbox[1] - self.bbox[0] + 1

    @property
    def width(self) -> int:
        return self.bbox[3] - self.bbox[2] + 1

    @property
    def center(self) -> tuple[float, float]:
        top, bottom, left, right = self.bbox
        return ((left + right) / 2.0, (top + bottom) / 2.0)


def find_text_mask(frame: np.ndarray, options) -> TextMask | None:
    """在字幕带里找最像"一行大字幕"的颜色。找不到返回 None。

    只扫下半屏、且不贴到画面最底：这批片子的字幕都在 65%~85% 高度，
    再往下是免责声明小字，扫进来会抢走候选。
    """
    frame_height = int(frame.shape[0])
    top = int(frame_height * options.band_top)
    band = frame[top:int(frame_height * options.band_bottom)]
    if band.shape[0] < 8:
        return None

    background = dominant_color(band)
    primary = _best_candidate(band, top, frame_height, background, options, None, False)
    if primary is not None and _trustworthy(primary, options):
        return primary

    dark = band.max(axis=2) < options.dark_level
    near_dark = grow(dark, options.fill_outline_pad) if dark.any() else dark
    refined = _best_candidate(band, top, frame_height, background, options,
                              near_dark, True)
    return refined or primary


def _trustworthy(mask: TextMask, options) -> bool:
    """亮色、分数够高的候选直接信；否则再走"贴黑边"的第二遍（白字压白背景）。"""
    return (luminance(mask.color) >= options.min_primary_luminance
            and mask.score >= options.min_primary_score)


def _best_candidate(band, top, frame_height, background, options, near_dark,
                    allow_promote: bool):
    """挑一个最像字幕的候选色。near_dark 给了就只留贴着黑边的像素（第二遍）。"""
    best: TextMask | None = None
    for color in color_candidates(band, options):
        mask = color_mask(band, color, options.color_tolerance)
        if near_dark is not None and luminance(color) >= 0.5:
            refined = mask & near_dark
            if int(refined.sum()) >= 30:
                mask = refined
        found = describe_mask(mask, band, top, frame_height, color, background,
                              options, allow_promote=allow_promote)
        if found is None:
            continue
        # 亮色更像"字"，深色更像描边/背景阴影 —— 剪映字幕基本都是白/黄这类亮填充。
        score = found.score + options.bright_bonus * luminance(found.color)
        if best is None or score > best.score:
            best = TextMask(color=found.color, outline_color=found.outline_color,
                            bbox=found.bbox, fill_count=found.fill_count,
                            runs=found.runs, score=score,
                            refined=near_dark is not None)
    return best


def row_groups(mask: np.ndarray, options) -> list[tuple[int, int]]:
    """按"有内容的行"切段。中间隔开超过 row_gap_px 就当成两块。"""
    rows = mask.any(axis=1)
    groups: list[tuple[int, int]] = []
    start = None
    gap = 0
    for index, filled in enumerate(rows):
        if filled:
            start = index if start is None else start
            gap = 0
        elif start is not None:
            gap += 1
            if gap >= options.row_gap_px:
                groups.append((start, index - gap))
                start = None
    if start is not None:
        groups.append((start, len(rows) - 1))
    return groups


def _group_score(mask, start: int, end: int, offset: int, frame_height: int,
                 frame_width: int, options):
    """这段行高够不够像一行字幕。够就像 (score, bbox, 填充像素数)。

    背景里同色的碎点会把包围盒撑大，所以按"这一列/这一行有多少个填充像素"
    再收一遍边：笔画列够密、背景碎点列够稀，一收就分开。
    """
    region = mask[start:end + 1]
    keep_cols = dense_axis(region.sum(axis=0), region.shape[0], options.column_trim_ratio)
    if keep_cols.size == 0:
        return None
    left, right = int(keep_cols[0]), int(keep_cols[-1])
    body = region[:, left:right + 1]
    keep_rows = dense_axis(body.sum(axis=1), body.shape[1], options.row_trim_ratio)
    if keep_rows.size == 0:
        return None
    top, bottom = start + int(keep_rows[0]), start + int(keep_rows[-1])
    bbox = (top, bottom, left, right)
    if not size_ok(bbox, frame_width, frame_height, options):
        return None
    if not position_ok(bbox, offset, frame_height, options):
        return None

    fill = int(mask[top:bottom + 1, left:right + 1].sum())
    density = float(fill) / max((bottom - top + 1) * (right - left + 1), 1)
    if not options.min_density <= density <= options.max_density:
        return None
    segments = segment_count(mask[top:bottom + 1, left:right + 1])
    if segments < options.min_segments:
        return None
    center = (offset + (top + bottom) / 2.0) / max(frame_height, 1)
    score = 0.5 * min(segments, 8) / 8.0 \
        + 0.25 * (1 - min(abs(density - 0.35) / 0.65, 1.0)) \
        + 0.25 * (1 - min(abs(center - 0.75) / 0.5, 1.0))
    return score, bbox, fill


def describe_mask(mask, band, offset: int, frame_height: int, color,
                  background, options, allow_promote: bool = False) -> TextMask | None:
    """把一个候选颜色的掩码变成"像不像字幕"的结论。

    同一个颜色可能在画面里出现好几处（白字 + 左边的白色资料卡），
    所以先按行切开、逐段判断，取最像字幕的那一段。
    """
    frame_width = band.shape[1]
    best = None
    for start, end in row_groups(mask, options):
        found = _group_score(mask, start, end, offset, frame_height,
                             frame_width, options)
        if found is not None and (best is None or found[0] > best[0]):
            best = (found[0], found[1], found[2], start, end)
    if best is None:
        return None

    _unused, bbox, fill_count, start, end = best
    sub = np.zeros_like(mask)
    sub[start:end + 1] = mask[start:end + 1]
    outline = outline_color(band, sub, color, background, options)
    runs = column_runs(mask[start:end + 1, bbox[2]:bbox[3] + 1])
    if allow_promote:
        promoted = promote_outline(band, mask, bbox, start, end, offset, color,
                                   options)
        if promoted is not None:
            return TextMask(**promoted)
    return TextMask(color=color, outline_color=outline,
                    bbox=(bbox[0] + offset, bbox[1] + offset, bbox[2], bbox[3]),
                    fill_count=fill_count, runs=runs, score=best[0],
                    line_height=bbox[1] - bbox[0] + 1,
                    outline_width=_outline_width(band, sub, outline, bbox, options)
                    if outline else 0.0)


def _outline_width(band, fill, color, bbox, options) -> float:
    """沿字的外轮廓量描边厚度：只取每一行最左/最右那段连续描边，取中位数。"""
    outline = color_mask(band, color, options.color_tolerance) & ~fill
    top, bottom, left, right = bbox
    widths: list[int] = []
    for row in range(top, bottom + 1):
        cols = np.where(fill[row, left:right + 1])[0]
        if cols.size == 0:
            continue
        for edge, direction in ((left + int(cols[0]), -1), (left + int(cols[-1]), 1)):
            count = 0
            x = edge + direction
            while left <= x <= right and outline[row, x]:
                count += 1
                x += direction
            if count:
                widths.append(count)
    return float(np.median(widths)) if widths else 0.0


def outline_color(band, mask, fill, background, options):
    """字周围那圈暗色（剪映的黑边）。找不到或像背景色就返回 None。"""
    pad = max(2, int(round(band.shape[0] * options.outline_pad_ratio)))
    ring = grow(mask, pad) & ~mask
    pixels = band[ring]
    if pixels.shape[0] < 50:
        return None
    keep = distance_map(pixels, fill) > options.color_tolerance
    pixels = pixels[keep]
    if pixels.shape[0] < 50:
        return None

    dark = pixels.mean(axis=1) < float(np.mean(fill)) * OUTLINE_LUM_RATIO
    pixels = pixels[dark]
    if pixels.shape[0] < 50:
        return None

    color = dominant_color(pixels)
    if image_distance(color, background) < options.background_distance:
        return None
    close = distance_map(pixels, color) <= options.color_tolerance
    if float(close.sum()) / pixels.shape[0] < options.min_outline_ratio:
        return None
    return color
