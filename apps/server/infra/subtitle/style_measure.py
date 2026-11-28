"""从原片量字幕样式：纯色字高、位置、字宽、字距、颜色。

为什么不用 `scripts/measure_style.py` 的网格搜索：那套要渲染几百次，
一条片子几十秒，自动出片等不起。这里把未知量拆开：
  · 字高/位置/颜色 —— 直接在一帧上按颜色量（见 `text_mask.py`）
  · 字宽 —— 用"有笔画的列数"跟参考渲染比（加字距不会多出笔画列）
  · 字距 —— 总宽里减掉字形宽之后剩下的空隙（见 `reference_render.py`）
实测 720p 样片整条 1~3 秒。

**纯色/花字**：单看一帧很难分，这里拿"填充像素密度"跟参考渲染比 ——
同样的字高下，纯色字的填充覆盖率应该接近；渐变/花纹会明显偏低。
不像纯色的样本跳过，由上层（style_probe）决定退回全局样式。
"""

import numpy as np

from . import text_mask
from .frame_sampling import probe_video, read_frames
from .measure_options import MeasureOptions
from .reference_render import MeasureError, render_references

#: 参考渲染的帧率放在 reference_render 里；这里只是转出去给上层用。
__all__ = ["MeasureError", "MeasureOptions", "measure_style"]


def measure_style(video, samples: list[dict], *, fonts_dir=None,
                  options: MeasureOptions | dict | None = None) -> dict:
    """量一条片子的字幕样式。返回逐行样本 + 全片的字宽/字距。

    samples 是 `[{start_frame, end_frame, text}]`；量不到纯色字幕时
    `samples` 为空、`skipped` 里写明原因，不抛异常（上层决定怎么提示）。
    """
    settings = options if isinstance(options, MeasureOptions) else MeasureOptions.from_dict(options)
    info = probe_video(video)
    canvas = (int(info.video.width), int(info.video.height))
    targets = _usable(samples, settings)
    frames = read_frames(video, [item["mid_frame"] for item in targets],
                          canvas, info.fps, settings)
    measured = [item for item in
                (_measure_one(frame, target, canvas, settings)
                 for frame, target in zip(frames, targets)) if item]
    if not measured:
        return _empty(canvas, targets)

    references = render_references(measured, canvas, fonts_dir, settings)
    _apply_reference(measured, references, canvas, settings)
    return _summary(measured, canvas, settings)


# ---------- 抽帧 ----------

def _usable(samples, options, limit: int | None = None) -> list[dict]:
    """只留够长、帧号合法的样本；每行取中间帧（淡入淡出时字最清楚）。"""
    chosen = []
    for item in samples:
        text = str(item.get("text") or "").strip()
        start, end = int(item.get("start_frame", 0)), int(item.get("end_frame", 0))
        visible = text.replace("\n", "")
        if not options.min_text_chars <= len(visible) <= options.max_text_chars:
            continue
        if end - start < 2:
            continue
        chosen.append({"text": text, "start_frame": start, "end_frame": end,
                       "measure_text": max(text.split("\n"), key=len),
                       "mid_frame": (start + end) // 2})
    return chosen[:limit if limit is not None else options.sample_limit]


# ---------- 单帧量测 ----------

def _measure_one(frame: np.ndarray, target: dict, canvas, options):
    """一帧 → 一行样本（含填充覆盖率，纯不纯等参考渲染再判）。"""
    mask = text_mask.find_text_mask(frame, options)
    if mask is None or mask.fill_count <= 0:
        return None
    width, height = canvas
    return {
        "text": target.get("measure_text") or target["text"],
        "start_frame": target["start_frame"],
        "end_frame": target["end_frame"],
        "color": text_mask.hex_color(mask.color),
        "outline_color": text_mask.hex_color(mask.outline_color) if mask.outline_color else None,
        "ink_height": mask.line_height or mask.height,
        "ink_width": mask.width,
        "outline_px": mask.outline_width,
        "refined": bool(mask.refined),
        "runs": mask.runs,
        "density": mask.fill_count / max(mask.height * mask.width, 1),
        "score": mask.score,
        "center_x": mask.center[0] / width, "center_y": mask.center[1] / height,
    }


# ---------- 合并成一份结果 ----------

def _apply_reference(measured, references, canvas, options) -> None:
    """用参考渲染把字高/字宽换算到"我们的字号口径"，并判纯色/花字。"""
    for item, reference in zip(measured, references):
        ref_height = max(reference["height"], 1)
        bias = item["ink_height"] * options.compression_bias_ratio
        target_height = item["ink_height"] + bias
        scale = target_height / ref_height
        item["size_pct"] = target_height * scale / canvas[1] * 100
        item["ref_width"] = reference["width"] * scale
        item["target_width"] = item["ink_width"] + bias
        item["target_height"] = target_height
        item["ref_height"] = ref_height
        item["glyph_width"] = _glyph_width(item["runs"]) + bias
        item["ref_glyph"] = _glyph_width(reference["runs"])
        # 暗红/渐变那类花字填充亮度低，按用户口径不算纯色（落回纯色主样式兜底）。
        # 贴着黑边筛出来的行（白字压白背景）填充密度口径不一样，跳过密度比，但亮度照查。
        bright = _srgb_luminance(item["color"]) >= options.min_fill_luminance
        density_ok = (options.min_fill_match <= item["density"]
                      / max(reference["density"], 1e-6) <= options.max_fill_match)
        item["pure"] = bool(bright and (item.get("refined") or density_ok))
        item["chars"] = max(len(item["text"]), 1)


def _srgb_luminance(hex_color: str) -> float:
    """颜色亮度（0~1），用来区分"亮色纯色字"和"暗色花字"。"""
    try:
        red, green, blue = (int(hex_color[index:index + 2], 16) for index in (1, 3, 5))
    except (TypeError, ValueError):
        return 0.0
    return (0.299 * red + 0.587 * green + 0.114 * blue) / 255.0


def _glyph_width(runs) -> float:
    """字形有多宽：取最宽的那几段笔画的中位数，细碎段（点、钩）不算。"""
    return float(np.median(text_mask.widest_runs(tuple(runs or ()))))


def _summary(measured, canvas, options) -> dict:
    pure = [item for item in measured if item["pure"]]
    if not pure:
        return _empty(canvas, measured,
                      reason="像花字或多色字，没对齐")
    accepted, dropped = _robust(pure, options)
    if not accepted:
        return _empty(canvas, measured, reason="每一行的字宽都对不上，没敢用")
    layout = _layout(accepted, canvas[1], options)
    sample_quality = _median([min(1.0, item["score"]) for item in accepted])
    confidence = min(1.0, layout["fit"] * sample_quality)
    skipped = [{"text": item["text"], "reason": "像花字或多色字，没对齐"}
               for item in measured if not item["pure"]]
    skipped += [{"text": item["text"], "reason": "这一行的字宽跟其他行对不上，没敢用"}
                for item in dropped]
    return {
        "canvas": list(canvas),
        "width_scale": layout["width_scale"],
        "letter_spacing_pct": layout["letter_spacing_pct"],
        "confidence": round(confidence, 3),
        "samples": [{"text": item["text"], "start_frame": item["start_frame"],
                     "end_frame": item["end_frame"], "color": item["color"],
                     "outline_color": item["outline_color"],
                     "size_pct": round(item["size_pct"], 4),
                     "position_x": round(item["center_x"], 4),
                     "position_y": round(item["center_y"], 4),
                     "confidence": round(min(1.0, item["score"]), 3),
                     "pure": True} for item in accepted],
        "skipped": skipped,
    }


def _robust(samples: list[dict], options) -> tuple[list[dict], list[dict]]:
    """按"每行自己算出来的字宽"踢掉离群的：量到免责声明/背景时这一行会差很远。"""
    scales = [_sample_scale(item) for item in samples]
    middle = float(np.median([item for item in scales if item > 0.01] or [1.0]))
    accepted, dropped = [], []
    for item, scale in zip(samples, scales):
        close = scale > 0.01 and abs(scale / middle - 1.0) <= options.max_scale_spread
        (accepted if close else dropped).append(item)
    return accepted, dropped


def _sample_scale(item: dict) -> float:
    """这一行自己的字宽倍数：字形宽按字高换算之后跟参考比。

    字形宽只跟"字宽倍数"有关；加字距只拉开字与字之间，不会把笔画变宽。
    """
    if item["ref_glyph"] <= 0 or item["glyph_width"] <= 0:
        return 0.0
    return (item["glyph_width"] / item["ref_glyph"]) * (item["ref_height"] / item["target_height"])


def _layout(samples: list[dict], canvas_height: int, options) -> dict:
    """字宽用字形宽比，字距用"总宽减掉字宽后剩下的空隙"。"""
    target = np.array([item["target_width"] for item in samples], dtype=float)
    reference = np.array([item["ref_width"] for item in samples], dtype=float)
    chars = np.array([max(item["chars"] - 1, 0) for item in samples], dtype=float)
    scales = [_sample_scale(item) for item in samples]
    if len(samples) < options.layout_min_samples or min(scales) <= 0.01:
        return _layout_without_samples(target, reference, options)
    return _glyph_layout(samples, scales, target, reference, chars, canvas_height, options)


def _glyph_layout(samples, scales, target, reference, chars, canvas_height, options) -> dict:
    width_scale = float(np.clip(np.median(scales), 0.5, 2.0))
    gaps = np.maximum(chars, 1)
    visual = float(np.median((target - width_scale * reference) / gaps))
    spacing = visual / width_scale
    spacing = float(np.clip(spacing, options.spacing_min_pct / 100 * canvas_height,
                            options.spacing_max_pct / 100 * canvas_height))
    predicted = width_scale * reference + width_scale * spacing * chars
    residual = float(np.sqrt(((target - predicted) ** 2).mean()) / max(target.mean(), 1.0))
    fit = max(0.0, 1 - residual / options.max_residual)
    pct = spacing / canvas_height * 100
    return {"width_scale": width_scale,
            "letter_spacing_pct": round(float(pct), 2), "fit": fit}


def _layout_without_samples(target, reference, options) -> dict:
    """样例行太少时只解字宽、字距记 0：两行样本解两个未知数会"什么都能对上"，不可信。"""
    denominator = float((reference * reference).sum())
    width_scale = float((target * reference).sum() / denominator) if denominator else 1.0
    width_scale = float(np.clip(width_scale, 0.5, 2.0))
    residual = float(np.abs(target - width_scale * reference).mean() / max(target.mean(), 1))
    return {"width_scale": width_scale, "letter_spacing_pct": 0.0,
            "fit": max(0.0, 1 - residual / options.max_residual) * 0.6}


def _empty(canvas, targets, reason: str = "没找到字幕") -> dict:
    return {"canvas": list(canvas), "width_scale": 1.0, "letter_spacing_pct": 0.0,
            "confidence": 0.0, "samples": [],
            "skipped": [{"text": item["text"], "reason": reason} for item in targets]}


def _median(values: list[float]) -> float:
    return float(np.median(values)) if values else 0.0
