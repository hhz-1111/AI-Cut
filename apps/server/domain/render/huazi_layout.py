"""给"花字字幕行"算叠放位置（预览和出片共用一份几何）。

为什么抽成纯函数：位置算错的话，预览和出片会差一截。这里只做纯数学，
不碰字体不碰 ffmpeg，所以前端预览接口和出片流程能拿到完全相同的数字。

花字的字高按这行字幕的**字墨迹高**算（`SubtitleStyle.ink_height_at`），
所以换字号、换画布、逐行覆盖字号都自动跟着变。
"""

from dataclasses import dataclass

from ..subtitle.metrics import INK_TO_FONT, REFERENCE_HEIGHT
from ..subtitle.text_width import char_ratio
from .effect_layout import has_row_effect
from .models import HuaziOverlaySpec


@dataclass(frozen=True)
class HuaziPlacement:
    """一行花字在画布上的位置和时段（画布像素）。"""

    style_id: str
    text: str
    start_frame: int
    end_frame: int
    ink_height: float
    x: int
    y: int
    #: 这一行字幕用的字体标签；花字跟着字幕字体走，别另造一套
    font: str = "特黑体"
    #: 这一行的入场动画（花字也能叠动画：逐字栅格 + 烘焙帧序列）
    animation_preset: str = ""
    animation_frames: int = 0
    #: 行样式的横向缩放（ASS 的 ScaleX）和字距（画布像素）
    width_scale: float = 1.0
    letter_spacing: float = 0.0
    #: 这一行字幕的 id（预览 pending 时退回 ASS 要用）
    line_id: str = ""

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame


def _spacing_of(line_style, canvas: tuple[int, int], _ink_height: float) -> float:
    """行样式字距 → 花字画布上的像素字距。

    **必须和普通字幕的 `\\fsp` 同一个口径**：`SubtitleStyle.letter_spacing` 是
    基准画布像素，换算到画布就是"画面高度百分比 × 画布高"。以前这里又乘了
    `font_px / REFERENCE_HEIGHT`（当成"字号百分比"），同一个 5% 普通字幕 64px、
    花字只有 3px（审计 P1-5）。花字第与字之间的间隔就是像素，不用再折算字号。
    """
    return line_style.letter_spacing * canvas[1] / REFERENCE_HEIGHT


def huazi_placement_of(line, style, canvas: tuple[int, int], advance_of=None) -> HuaziPlacement | None:
    """一行字幕的花字几何；这行没绑花字返回 None。"""
    placements = huazi_placements_of_line(line, style, canvas, advance_of)
    return placements[0] if placements else None


def huazi_placements_of_line(line, style, canvas: tuple[int, int],
                             advance_of=None) -> list[HuaziPlacement]:
    """一行字幕 → 一条或多条花字几何（按每段字用的花字拆）。

    两行字幕必须拆成两个 one-line 花字：花字栅格器按"整段文字的总墨迹高"
    反推字号，两行一起画会把字号压成一半，看起来就是原来的字幕被缩小/挤乱。
    """
    runs = _styled_runs(line)
    if not runs:
        return []
    line_style = getattr(line, "style", None) or style
    ink_height = line_style.ink_height_at(canvas)
    animation = getattr(line, "animation", None)
    preset = "" if animation is None or animation.is_none else animation.preset
    frames = (animation.frames or 0) if preset else 0
    spacing = _spacing_of(line_style, canvas, ink_height)
    text_lines = str(line.text or "").split("\n")
    middle = (len(text_lines) - 1) / 2.0
    placed: list[HuaziPlacement] = []
    offset = 0
    for index, text in enumerate(text_lines):
        y = line_style.center_at(
            canvas, (index - middle) * line_style.line_advance_at(canvas))[1]
        placed.extend(_placements_of_line(runs, line, line_style, canvas,
                                          text, offset, y, ink_height, spacing,
                                          preset, frames, advance_of))
        offset += len(text) + 1
    return placed


def _placements_of_line(runs, line, line_style, canvas, text: str, offset: int,
                        y: int, ink_height: float, spacing: float,
                        preset: str, frames: int,
                        advance_of=None) -> list[HuaziPlacement]:
    """一条视觉行里的每段花字：按字符进距算它在整行里的左右位置。"""
    x_center = line_style.center_at(canvas)[0]
    rows = _runs_in_line(runs, offset, text)
    total = _advance_span(text, 0, len(text), rows, ink_height, canvas,
                          line_style, spacing, advance_of)
    placed: list[HuaziPlacement] = []
    for run_style, size_pct, start, end in rows:
        piece = text[start:end]
        if not piece.strip():
            continue
        before = _advance_span(text, 0, start, rows, ink_height, canvas,
                               line_style, spacing, advance_of)
        width = _advance_span(text, start, end, rows, ink_height, canvas,
                              line_style, spacing, advance_of)
        run_ink = (float(size_pct) / 100 * canvas[1]
                   if isinstance(size_pct, (int, float)) else ink_height)
        placed.append(HuaziPlacement(
            style_id=run_style.id,
            text=piece,
            start_frame=line.start_frame,
            end_frame=line.end_frame,
            ink_height=run_ink,
            x=round(x_center - total / 2 + before + width / 2),
            y=y,
            font=line_style.font,
            animation_preset=preset,
            animation_frames=frames,
            width_scale=line_style.width_scale,
            letter_spacing=spacing,
            line_id=str(getattr(line, "line_id", "") or ""),
        ))
    return placed


def _styled_runs(line) -> list[tuple[object, int, int]]:
    """把这一行按"每个字用哪种花字"切成连续段。整行花字是底色，范围花字覆盖它。"""
    whole = getattr(line, "huazi", None)
    text = str(line.text or "")
    styles: list = [(whole, None)] * len(text)
    for item in getattr(line, "huazi_ranges", ()) or ():
        start, end = int(item.get("start", -1)), int(item.get("end", -1))
        style = item.get("huazi")
        if style is None or end <= start:
            continue
        key = (style, item.get("size_pct"))
        for index in range(max(start, 0), min(end, len(text))):
            styles[index] = key
    runs: list[tuple[object, object, int, int]] = []
    index = 0
    while index < len(text):
        style, size = styles[index]
        end = index
        while end < len(text) and styles[end] == (style, size):
            end += 1
        if style is not None:
            runs.append((style, size, index, end))
        index = end
    return runs


def _runs_in_line(runs, offset: int, text: str) -> list[tuple[object, object, int, int]]:
    """把整段的 run 下标换成本视觉行内的相对下标；跨行时按行裁开。"""
    rows: list[tuple[object, object, int, int]] = []
    for style, size, start, end in runs:
        left = max(start, offset) - offset
        right = min(end, offset + len(text)) - offset
        if right > left:
            rows.append((style, size, left, right))
    return rows


def _advance_span(text: str, start: int, end: int, rows, ink_height: float,
                  canvas, line_style, spacing: float, advance_of=None) -> float:
    """一段字按每字自己的字号算进距（选字字号不同也能对齐）。"""
    total = 0.0
    for index in range(start, end):
        ink = _ink_at(index, rows, ink_height, canvas)
        if advance_of is not None:
            em = advance_of(line_style.font, text[index])
            if em:
                font_px = (ink + 0.5) / INK_TO_FONT
                total += em * font_px * line_style.width_scale
            else:
                total += char_ratio(text[index]) * ink * line_style.width_scale
        else:
            total += char_ratio(text[index]) * ink * line_style.width_scale
        if index > start:
            total += spacing
    return total


def _ink_at(index: int, rows, ink_height: float, canvas) -> float:
    """第 index 个字用多大墨迹高：落在带字号的选字段里就按选字段，否则用整行。"""
    for _style, size_pct, start, end in rows:
        if start <= index < end and isinstance(size_pct, (int, float)):
            return float(size_pct) / 100 * canvas[1]
    return ink_height


def huazi_placements(lines, style, canvas: tuple[int, int],
                     advance_of=None) -> list[HuaziPlacement]:
    """挑出绑了花字的行，算每行的字高和中心。

    走整行特效的行要跳过：花字图会被烤进特效层，不能再单独叠一张（会重影）。
    """
    placed: list[HuaziPlacement] = []
    for line in lines:
        if _has_row_effect(line):
            continue
        placed.extend(huazi_placements_of_line(line, style, canvas, advance_of))
    return placed


def huazi_overlay_of(line, style, canvas: tuple[int, int]) -> HuaziOverlaySpec | None:
    """一行字幕 → 花字 PNG 条目（给整行特效当"文字层"用）。"""
    placement = huazi_placement_of(line, style, canvas)
    return None if placement is None else _spec_of(placement, 0, canvas)


def huazi_overlays(lines, style, canvas: tuple[int, int],
                   advance_of=None) -> list[HuaziOverlaySpec]:
    """花字行 → 施工单里的叠加条目。预览接口也走这里，保证两边帧区间一致。"""
    return [_spec_of(placement, index, canvas)
            for index, placement in enumerate(
                huazi_placements(lines, style, canvas, advance_of))]


def _spec_of(item: HuaziPlacement, index: int,
             canvas: tuple[int, int]) -> HuaziOverlaySpec:
    return HuaziOverlaySpec(
        id=f"huazi_{index}",
        style_id=item.style_id,
        text=item.text,
        start_frame=item.start_frame,
        end_frame=item.end_frame,
        ink_height=item.ink_height,
        x=item.x,
        y=item.y,
        canvas_w=canvas[0],
        canvas_h=canvas[1],
        font=item.font,
        animation_preset=item.animation_preset,
        animation_frames=item.animation_frames,
        width_scale=item.width_scale,
        letter_spacing=item.letter_spacing,
        line_id=item.line_id,
    )


def _has_row_effect(line) -> bool:
    return has_row_effect(line)
