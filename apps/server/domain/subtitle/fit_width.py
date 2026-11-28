"""一行字幕最宽占画布多少、超了要缩多少 —— 出片和预览共用这一份。

为什么单独一个模块：预览和成片必须是**同一套字号**。以前两边各算各的，
预览里看着刚好、出片却缩了（或者反过来），用户会以为是两个 bug。

口径：一行字最宽占画布宽的 `MAX_WIDTH_RATIO`（0.90，用户验收过的一版）。
超了就按比例缩这一行的字号，**不改字、不拆行**。

`shrink_ratio` 是幂等的：已经缩到刚好放下的行再算一次比例是 1。
（字距不跟着字号缩，所以不能直接拿"限宽/估宽"再缩第二次 ——
这里从文字部分反解比例，缩完再算正好等于限宽。）
"""

from dataclasses import replace

from .metrics import REFERENCE_HEIGHT
from .style import SubtitleLine, SubtitleStyle
from .text_width import text_width_px

#: 一行字幕最宽占画布宽的比例。超了会被画面裁掉，按比例缩该行字号。
MAX_WIDTH_RATIO = 0.90
#: 浮点往返的容差：算出来 0.9999999999 也当成"不用缩"，否则预览再套一次会微缩。
_EPS = 1e-9


def estimated_width(text: str, style: SubtitleStyle,
                    canvas: tuple[int, int]) -> float:
    """一行字大概多宽（像素）：字墨宽 × 横向加宽 + 字距。"""
    return _text_part(text, style, canvas) + _spacing_part(text, style, canvas)


def shrink_ratio(text: str, style: SubtitleStyle,
                 canvas: tuple[int, int]) -> float:
    """这一行要缩到原字号的多少倍（1 = 不用缩，≤1）。"""
    limit = canvas[0] * MAX_WIDTH_RATIO
    text_part = _text_part(text, style, canvas)
    if text_part <= 0:
        return 1.0
    if text_part + _spacing_part(text, style, canvas) <= limit + _EPS:
        return 1.0
    # 字距不随字号缩放，所以先从限宽里扣掉它，再按"文字宽度与字号成正比"反解。
    ratio = min(1.0, max((limit - _spacing_part(text, style, canvas)) / text_part, 0.0))
    return 1.0 if ratio >= 1.0 - _EPS else ratio


def fitted_line(line: SubtitleLine, base_style: SubtitleStyle,
                canvas: tuple[int, int]) -> tuple[SubtitleLine, float]:
    """按需缩这一行的字号，返回（行, 缩放比例）。比例 = 1 就是没动。

    用户手调过这一行（`manual_style`）时不缩：面板改多大就是多大。
    """
    if line.manual_style:
        return line, 1.0
    style = line.style or base_style
    ratio = shrink_ratio(line.text, style, canvas)
    if ratio >= 1.0:
        return line, 1.0
    return replace(line, style=replace(style, size=style.size * ratio)), ratio


def fit(lines: list[SubtitleLine], base_style: SubtitleStyle,
        canvas: tuple[int, int]) -> list[SubtitleLine]:
    """把一轨字幕全部缩到画布 90% 以内（幂等：已经放得下的行原样返回）。"""
    return [fitted_line(line, base_style, canvas)[0] for line in lines]


def applies(subtitles: dict | None) -> bool:
    """只有"量过样式的工程"才缩字；老工程/用户手调样式保持原渲染行为。"""
    source = (subtitles or {}).get("style_source")
    if not source:
        return False
    if isinstance(source, dict) and source.get("kind") == "manual":
        return False
    return True


def _text_part(text: str, style: SubtitleStyle,
               canvas: tuple[int, int]) -> float:
    return text_width_px(text, style.ink_height_at(canvas)) * style.width_scale


def _spacing_part(text: str, style: SubtitleStyle,
                  canvas: tuple[int, int]) -> float:
    spacing = style.letter_spacing * (canvas[1] / REFERENCE_HEIGHT)
    return spacing * max(len(text) - 1, 0)
