"""逐行量测：原片字幕常是混合样式，每行各量各的。

数一下 sample_v01：大部分行黄字黑边 4.4~4.6%、一部分白字 4.7~5.5%、
一行白字红边、个别强调行 6.7%。把不同字号混在一起回归只会得到"都不对"，
所以字号/位置/颜色逐行给，字宽和字距才用主组（行数最多那组）回归解一次。
"""

from dataclasses import replace

import numpy as np

from . import text_mask
from .font_match import match_font
from .frame_sampling import probe_video, read_frames
from .line_rows import (
    hex_distance as _hex_distance,
    stable_rows as _stable_rows,
    stable_targets as _stable_targets,
)
from .reference_render import render_references
from .style_measure import (
    MeasureOptions,
    _apply_reference,
    _empty,
    _layout,
    _median,
    _sample_scale,
)


def measure_lines(video, samples: list[dict], *, fonts_dir=None,
                  options: MeasureOptions | dict | None = None) -> dict:
    """逐行量测：每行自己的字号/位置/颜色，字宽和字距用主组回归。

    为什么不能沿用 measure_style：原片字幕常是混合样式（黄字 4.5%、白字 5.2%、
    强调行 6.7%），把不同字号混在一起回归只会得到"都不对"。
    """
    settings = options if isinstance(options, MeasureOptions) else MeasureOptions.from_dict(options)
    info = probe_video(video)
    canvas = (int(info.video.width), int(info.video.height))
    targets = _stable_targets(samples, settings)
    if not targets:
        return _empty(canvas, [])
    frames = read_frames(video, [frame for target in targets
                                 for frame in target["probe_frames"]],
                         canvas, info.fps, settings)
    measured = _stable_rows(targets, frames, canvas, settings)
    if not measured:
        return _empty(canvas, targets)
    matched = match_font(video, measured, canvas, info.fps, fonts_dir, settings)
    settings = replace(settings, font=matched.internal)
    references = render_references(measured, canvas, fonts_dir, settings)
    _apply_reference(measured, references, canvas, settings)
    return _with_font(_line_summary(measured, canvas, settings), matched)


def _with_font(summary: dict, matched) -> dict:
    """把字体识别结论挂到量测结果上，交给 style_probe 写进工程样式。"""
    summary["font"] = matched.font
    summary["font_internal"] = matched.internal
    summary["font_confidence"] = matched.confidence
    summary["font_scores"] = dict(matched.scores)
    if matched.warning:
        summary["font_warning"] = matched.warning
    return summary


def _line_summary(measured, canvas, options) -> dict:
    """逐行结果：字号/位置/颜色每行各算各的；pure 的行一律保留（不按宽度误杀）。

    主样式只给"花字/没量到"的行兜底；具体哪一组当主样式由 `style_probe` 按
    最终字幕行的数量决定（人眼看到最多的那种）。
    """
    for item in measured:
        if item["pure"] and not _shape_ok(item, canvas[1], options):
            item["pure"] = False
            item["reason"] = "这一行像动画中间帧，没敢用"
    pure = [item for item in measured if item["pure"]]
    if not pure:
        return _empty(canvas, measured, reason="像花字或多色字，没对齐")

    layout_rows = _layout_rows(pure, canvas[1], options)
    layout = _layout(layout_rows, canvas[1], options)
    quality = _median([min(1.0, item["score"]) for item in layout_rows])
    skipped = [{"text": item["text"],
                "reason": item.get("reason") or "像花字或多色字，没对齐"}
               for item in measured if not item["pure"]]
    return {
        "canvas": list(canvas),
        "width_scale": layout["width_scale"],
        "letter_spacing_pct": layout["letter_spacing_pct"],
        "outline_pct": _median([item.get("outline_px", 0.0) for item in pure])
        / max(canvas[1], 1) * 100,
        "confidence": round(min(1.0, 0.25 + 0.75 * layout["fit"] * quality), 3),
        "main": _main_of(_cluster_by_color(pure, options.color_merge_distance)[0]),
        "samples": [{**_row_of(item, canvas[1]), "pure": item["pure"]}
                    for item in measured],
        "skipped": skipped,
    }


def _trusted_rows(pure, options):
    """按"每行自己算出来的字宽"挑大部队；返回 (可信行, 字宽中位数)。"""
    clean = [item for item in pure if not item.get("refined")]
    scales = [_sample_scale(item) for item in clean]
    middle = _median([value for value in scales if value > 0.01] or [1.0])
    trusted = [item for item, value in zip(clean, scales)
               if value > 0.01 and abs(value / middle - 1.0) <= options.layout_scale_spread]
    return trusted, middle


def _layout_rows(pure: list[dict], canvas_height: int, options) -> list[dict]:
    """解字宽/字距只挑"宽度互相说得通"的纯色行；挑不出就退回全部纯色行。

    注意：这里只是**算布局**用，不会因为宽度对不上把某行判成花字 ——
    强调行/带空格的行照样保留自己的 override。
    """
    clean = [item for item in pure if not item.get("refined")]
    trusted, _middle = _trusted_rows(pure, options)
    candidates = trusted if len(trusted) >= options.layout_min_samples else (clean or pure)
    layout = _layout(candidates, canvas_height, options)
    consistent = [item for item in candidates
                  if _width_fits(item, layout, 0.12, canvas_height)]
    if len(consistent) >= options.layout_min_samples:
        return consistent
    return candidates


def _width_fits(item: dict, layout: dict, tolerance: float,
                canvas_height: int) -> bool:
    """这一行的总宽跟"主样式推出来的宽"差多少。差太多说明量到的是别的东西。"""
    gaps = max(item["chars"] - 1, 0)
    spacing = layout["letter_spacing_pct"] / 100 * canvas_height
    predicted = layout["width_scale"] * (item["ref_width"] + spacing * gaps)
    return abs(item["target_width"] - predicted) <= tolerance * max(predicted, 1.0)


def _row_of(item: dict, canvas_height: int) -> dict:
    """一行样本 → 可写进 override 的字段（含这一行自己的字宽倍数和字距）。"""
    width_scale, spacing_pct = _row_shape(item, canvas_height)
    return {"text": item["text"], "start_frame": item["start_frame"],
            "end_frame": item["end_frame"], "color": item["color"],
            "outline_color": item["outline_color"],
            "size_pct": round(item["size_pct"], 4),
            "position_x": round(item["center_x"], 4),
            "position_y": round(item["center_y"], 4),
            "width_scale": round(width_scale, 4),
            "letter_spacing_pct": round(spacing_pct, 3),
            "confidence": round(min(1.0, item["score"]), 3)}


def _row_shape(item: dict, canvas_height: int) -> tuple[float, float]:
    """字宽倍数取"字形宽比"，字距取"总宽减掉字形宽后剩下的空隙"。

    白字行/强调行在原片里比黄字窄（每个字更瘦），全局 width_scale 修不了，
    所以每行都要带自己的 (width_scale, letter_spacing_pct)。
    """
    scale, spacing_pct = _raw_shape(item, canvas_height)
    width_scale = min(max(scale, 0.5), 2.0) if scale > 0.01 else 1.0
    return width_scale, min(max(spacing_pct, -5.0), 10.0)


def _raw_shape(item: dict, canvas_height: int) -> tuple[float, float]:
    """原始字宽倍数 = 源片总宽 / 参考渲染总宽。

    不用"笔画段宽比"：白字行贴着黑边筛出来的笔画段不稳（同一行能差 0.7~1.7），
    总宽比更稳，且天然把字距/字形差一起折进横向缩放里。
    """
    reference = item["ref_width"]
    scale = item["target_width"] / reference if reference > 1e-6 else 1.0
    return scale, 0.0


def _shape_ok(item: dict, canvas_height: int, options) -> bool:
    """字宽/字距超出合理范围 → 动画中间帧或量到别的东西，不写 override。"""
    width_scale, spacing_pct = _raw_shape(item, canvas_height)
    return (options.line_width_scale_min <= width_scale
            <= options.line_width_scale_max
            and options.line_spacing_min_pct <= spacing_pct
            <= options.line_spacing_max_pct)


def _main_of(rows: list[dict]) -> dict:
    return {"color": _mean_hex(rows, "color"),
            "outline_color": _mean_hex(rows, "outline_color") or None,
            "size_pct": round(_median([item["size_pct"] for item in rows]), 4),
            "position_x": round(_median([item["center_x"] for item in rows]), 4),
            "position_y": round(_median([item["center_y"] for item in rows]), 4)}


def _cluster_by_color(rows: list[dict], limit: float) -> list[list[dict]]:
    """按（字色, 描边色）聚类，条数最多的那组是主样式。"""
    groups: list[list[dict]] = []
    keys: list[tuple[str, str]] = []
    for item in rows:
        color = str(item["color"] or "#FFFFFF")
        outline = str(item["outline_color"] or "")
        for index, (group_color, group_outline) in enumerate(keys):
            if (_hex_distance(color, group_color) <= limit
                    and _hex_distance(outline, group_outline) <= limit):
                groups[index].append(item)
                break
        else:
            keys.append((color, outline))
            groups.append([item])
    return sorted(groups, key=len, reverse=True)


def _mean_hex(rows: list[dict], key: str) -> str:
    values = [text_mask.rgb_of(item[key]) for item in rows if item.get(key)]
    if not values:
        return "" if key == "outline_color" else "#FFFFFF"
    mean = np.asarray(values, dtype=np.float32).mean(axis=0)
    return "#%02X%02X%02X" % tuple(int(round(value)) for value in mean)
