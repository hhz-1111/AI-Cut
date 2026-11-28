"""认字：原片字幕用的是哪款团队字体。

**为什么不能只比宽度**：字宽比会被「横向缩放」吸收 —— 同一行字拉宽 5%
和换一款宽 5% 的字体，在宽度上长得一模一样。原片本来就有 1.0~1.1 的
横向缩放（见 metrics.DEFAULT_WIDTH_SCALE），所以宽度拟合会把字体认错。

**这里怎么认**：把同一行字用每个候选字体各渲一遍，两边都取"填充二值图"，
裁到包围盒、归一化成 24×64 的网格（保留笔画粗细），算像素差。
字形结构差得远（黑体 vs OPPO）一眼就看出来，字重差（B/H/M/R/L）体现在
归一化后的笔画粗细上。再补两路便宜的信号：填充密度比、笔画段宽度分布。
三路都不看"绝对宽度"，所以横向缩放骗不了它。

只在第一名明显领先时才改字体；分不清就回退默认字体（特黑体），
给低 confidence 和一句给人看的提醒 —— 宁可不动，也别把字幕换成错的字。
"""

from dataclasses import dataclass

import numpy as np

from ...domain.subtitle.fonts import DEFAULT_FONT, TEHEI_INTERNAL, selectable_fonts
from . import text_mask
from .frame_sampling import read_frames
from .measure_options import MeasureOptions
from .reference_render import render_candidate_frames

#: 字号归一化后的网格。行多一点看笔画粗细，列多一点看结构；再大就只剩对齐噪声。
GRID_ROWS = 24
GRID_COLS = 64

#: 三路信号的权重。字形为主：宽度/密度会被横向缩放和取色口径带偏。
SHAPE_WEIGHT = 0.55
DENSITY_WEIGHT = 0.15
RUNS_WEIGHT = 0.15
ASPECT_WEIGHT = 0.15

#: 密度比的容忍范围（取 log）：0.35 ≈ 允许 42% 的偏差，超出记 0 分。
DENSITY_LOG_TOLERANCE = 0.35

#: 笔画段宽度（按字高归一化后）的平均差容忍范围：0.06 ≈ 6% 字高。
RUNS_TOLERANCE = 0.06


@dataclass(frozen=True)
class FontMatch:
    """字体识别结论。分不清时 fallback=True，字体回退默认特黑体。"""

    font: str
    internal: str
    confidence: float
    scores: dict[str, float]
    fallback: bool = False
    warning: str = ""


def match_font(video, measured: list[dict], canvas, fps, fonts_dir,
               options: MeasureOptions) -> FontMatch:
    """逐候选字体渲参考帧，跟原片同一行的填充二值图比字形。

    失败（渲染不出来/样本不够）时不抛异常：字体识别是锦上添花，
    不能因为它把整个样式量测带崩 —— 回退默认字体继续量尺寸。
    """
    rows = _picked(measured, options)
    if len(rows) < options.font_match_min_rows:
        return _untested()
    try:
        source = _source_masks(video, rows, canvas, fps, options)
    except Exception:  # noqa: BLE001 —— 读帧失败就回退默认字体，别带崩量测
        return _untested()
    pairs = [(row, facts) for row, facts in zip(rows, source)
             if facts is not None and _same_line(row, facts)]
    if len(pairs) < options.font_match_min_rows:
        return _untested()
    rows = [row for row, _ in pairs]
    grids = [facts for _, facts in pairs]

    try:
        frames = render_candidate_frames(
            rows, canvas, fonts_dir, options,
            [choice.internal for choice in selectable_fonts()])
    except Exception:  # noqa: BLE001 —— 字体识别坏了不能拖垮样式量测
        return _untested()
    scores = _score(rows, grids, frames, options)
    return decide(scores, options)


def _same_line(row: dict, facts: dict) -> bool:
    """源帧掩码必须跟这一行是同一行：两行字幕/背景把 bbox 撑高时直接丢掉。"""
    height = float(row.get("ink_height") or 0)
    if height <= 0:
        return False
    return abs(float(facts["height"]) - height) <= max(4.0, height * 0.12)


def _picked(measured: list[dict], options: MeasureOptions) -> list[dict]:
    """挑几行适合比字形的：字数适中、不是贴黑边补出来的、颜色亮。"""
    rows = []
    for item in measured:
        text = str(item.get("text") or "").strip()
        if not options.font_match_min_chars <= len(text) <= options.font_match_max_chars:
            continue
        if item.get("refined"):
            continue
        rows.append(item)
    if not rows:
        return rows
    heights = [float(item.get("ink_height") or 0) for item in rows]
    middle = float(np.median([height for height in heights if height > 0] or [0.0]))
    if middle <= 0:
        return rows
    rows = [item for item in rows
            if abs(float(item.get("ink_height") or 0) - middle) <= middle * 0.2]
    return rows[:options.font_match_rows]


def _source_masks(video, rows: list[dict], canvas, fps, options) -> list[dict | None]:
    """重读这几行的稳定帧，量出跟参考帧同口径的填充二值图特征。

    源片必须走 `find_text_mask`：画面里可能还有跟字幕同色的别的东西（白墙、
    资料卡），只按颜色抠会把它们并进包围盒，字形就全乱了。
    """
    frames = read_frames(video, [int(row["probe_frame"]) for row in rows],
                         canvas, fps, options)
    return [_source_facts(frame, options) for frame in frames]


def _source_facts(frame, options) -> dict | None:
    found = text_mask.find_text_mask(frame, options)
    if found is None or found.refined:
        return None
    mask = text_mask.color_mask(frame, found.color, options.color_tolerance)
    top, bottom, left, right = found.bbox
    return _facts_of(mask[top:bottom + 1, left:right + 1])


def _mask_facts(frame, color, options) -> dict | None:
    """参考帧 → 填充二值图特征。颜色是已知的，不用再扫一遍颜色直方图。

    用**源片量到的同一个填充色**渲参考帧、又用同一个容差取掩码，
    两边的取色口径才一致（黄色字幕尤其明显）。
    """
    top = int(frame.shape[0] * options.band_top)
    bottom = int(frame.shape[0] * options.band_bottom)
    mask = text_mask.color_mask(frame[top:bottom], text_mask.rgb_of(color),
                                options.color_tolerance)
    box = text_mask.bounding_box(mask)
    if box is None:
        return None
    upper, lower, left, right = box
    return _facts_of(mask[upper:lower + 1, left:right + 1])


def _facts_of(region) -> dict | None:
    if region.size == 0 or not region.any():
        return None
    return {"grid": _grid(region), "density": float(region.mean()),
            "runs": text_mask.column_runs(region),
            "height": int(region.shape[0]),
            "width": int(region.shape[1])}


def _grid(region) -> np.ndarray:
    """二值图 → 固定大小网格（块均值）。先把尺寸补齐到至少一格，避免空块。"""
    values = np.asarray(region, dtype=np.float32)
    pad_bottom = max(0, GRID_ROWS - values.shape[0])
    pad_right = max(0, GRID_COLS - values.shape[1])
    values = np.pad(values, ((0, pad_bottom), (0, pad_right)))
    values = _axis_means(_axis_means(values, GRID_ROWS, axis=0), GRID_COLS, axis=1)
    return values


def _axis_means(values: np.ndarray, count: int, axis: int) -> np.ndarray:
    edges = np.linspace(0, values.shape[axis], count + 1).astype(int)
    sums = np.add.reduceat(values, edges[:-1], axis=axis)
    sizes = np.maximum(np.diff(edges), 1)
    shape = [1, 1]
    shape[axis] = count
    return sums / sizes.reshape(shape)


def _score(rows, grids, frames, options) -> dict[str, float]:
    """每个候选字体的分数：逐行三路打分，先踢掉"连最像的候选都对不上"的行。

    那种行多半是 OCR 文案跟画面上的字不一致、或者掩码量到了背景 ——
    留着会把所有候选一起拉低，还会把结论带偏。
    """
    table = {}
    for choice in selectable_fonts():
        table[choice.label] = [_row_score(row, grid, frame, options)
                               for row, grid, frame in
                               zip(rows, grids, frames[choice.internal])]
    best_of_row = [max(values[index] for values in table.values())
                   for index in range(len(rows))]
    keep = [index for index, best in enumerate(best_of_row)
            if best >= options.font_match_row_floor]
    if len(keep) < options.font_match_min_rows:
        return {}
    return {label: round(float(np.median([values[index] for index in keep])), 4)
            for label, values in table.items()}


def _row_score(row: dict, source: dict, frame, options) -> float:
    """一行样本跟候选字体渲染帧的相似度（0~1，越高越像）。"""
    reference = _mask_facts(frame, row["color"], options)
    if reference is None:
        return 0.0
    shape = 1.0 - float(np.abs(source["grid"] - reference["grid"]).mean())
    density = _density_similarity(source["density"], reference["density"])
    runs = _run_similarity(source, reference)
    aspect = _aspect_similarity(source, reference)
    return (SHAPE_WEIGHT * shape + DENSITY_WEIGHT * density
            + RUNS_WEIGHT * runs + ASPECT_WEIGHT * aspect)


def _aspect_similarity(source: dict, reference: dict) -> float:
    """整行宽高比。字形宽度不同（思源 vs OPPO）时，这一路能拉开差距。"""
    first = float(source.get("width") or 0) / max(float(source.get("height") or 0), 1)
    second = float(reference.get("width") or 0) / max(float(reference.get("height") or 0), 1)
    if first <= 0 or second <= 0:
        return 0.0
    return max(0.0, 1.0 - abs(float(np.log(first / second))) / 0.12)


def _density_similarity(first: float, second: float) -> float:
    if first <= 0 or second <= 0:
        return 0.0
    return max(0.0, 1.0 - abs(float(np.log(first / second))) / DENSITY_LOG_TOLERANCE)


def _run_similarity(source: dict, reference: dict) -> float:
    """笔画段宽度分布：都按各自字高归一化后逐段比，段数对不上就退到均值比。"""
    first = np.asarray(source["runs"], dtype=float) / max(source["height"], 1)
    second = np.asarray(reference["runs"], dtype=float) / max(reference["height"], 1)
    if not first.size or not second.size:
        return 0.0
    if len(first) == len(second) and len(first) >= 2:
        gap = float(np.median(np.abs(first - second)))
    else:
        gap = abs(float(first.mean() - second.mean()))
    return max(0.0, 1.0 - gap / RUNS_TOLERANCE)


def decide(scores: dict[str, float],
           options: MeasureOptions | None = None) -> FontMatch:
    """分数 → 结论。第一名没明显领先（或整体分太低）就回退默认字体。"""
    settings = options or MeasureOptions()
    ordered = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    if not ordered:
        return _untested()
    label, best = ordered[0]
    second = ordered[1][1] if len(ordered) > 1 else 0.0
    gap = best - second
    weak = best < settings.font_match_min_score or gap < settings.font_match_margin
    confidence = _confidence(best, gap, settings)
    if weak:
        if (label == DEFAULT_FONT and best >= settings.font_match_min_score
                and "思源黑体" in scores
                and best - scores["思源黑体"] <= settings.font_match_margin):
            # 特黑体和思源字重太接近；分不清时优先思源（团队新片常用），别再默认回特黑。
            choice = next(item for item in selectable_fonts() if item.label == "思源黑体")
            return FontMatch(choice.label, choice.internal, max(confidence, 0.45), scores,
                             warning="原片字体在特黑体/思源之间分不太清，先按思源认，建议核对")
        return FontMatch(DEFAULT_FONT, TEHEI_INTERNAL, min(confidence, 0.4), scores,
                         fallback=True,
                         warning="原片字体的字形分不太清，这次先按特黑体出")
    choice = next(item for item in selectable_fonts() if item.label == label)
    warning = ""
    if confidence < 0.5:
        # 低置信度也采用（总比永远写死特黑体强），但必须告诉人“自己看一眼”。
        warning = (f"原片字体识别置信度偏低（{confidence:.2f}），"
                   f"这次按「{choice.label}」认；建议核对几行字幕字形")
    return FontMatch(choice.label, choice.internal, confidence, scores,
                     warning=warning)


def _confidence(best: float, gap: float, options: MeasureOptions) -> float:
    spread = gap / max(options.font_match_margin_full, 1e-6)
    floor = (best - options.font_match_min_score) / max(1.0 - options.font_match_min_score,
                                                        1e-6)
    return round(min(1.0, max(0.0, 0.6 * spread + 0.4 * floor)), 3)


def _untested() -> FontMatch:
    return FontMatch(DEFAULT_FONT, TEHEI_INTERNAL, 0.0, {}, fallback=True)
