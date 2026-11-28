"""把带入场动画的字幕行写成 ASS 事件（一行 → 若干条 Dialogue）。

只管"事件长什么样"：位置、颜色、动画标签、文字排版。Style 行、底框、
普通字幕的拼装都在 ass_writer / ass_box / ass_event，这里不重复。

多行字幕：**每个视觉行各建一份 layout、各自生成事件**，换行符不参与逐字动画
（以前整段文本当成一行算中心，两行会被拼成一条横线并超出画布，审计 P0-1）。

逐字高亮/选字花字：事件文本走 `rich_markup`，按"这段字在整条字幕里的字符下标"
查区间，所以颜色/描边/字号/hidden 在带动画的行上也生效（审计 P1-4）。
"""

from fractions import Fraction

from .animation_spec import resolve_frames
from .animation_tags import build_events, make_layout
from .ass_event import event_block, line_color_tags, line_override_tags
from .ass_text import rich_markup, visual_lines
from .metrics import REFERENCE_HEIGHT, ass_font_size
from .style import SubtitleLine, SubtitleStyle


def animated_blocks(line: SubtitleLine, style: SubtitleStyle,
                    canvas: tuple[int, int], fps: Fraction, catalog) -> list[str]:
    """一条带动画的行 → 若干条 Dialogue 行。

    `line.animation` 必须是已经解析过帧数的（`subtitle_track` 负责夹时长）；
    万一没给帧数，这里按预设默认值补上。
    """
    preset = catalog.resolve(line.animation)
    frames = resolve_frames(line.animation, fps, catalog.policy, preset.default_sec)
    rows = visual_lines(line.text)
    base_x, base_y = _center_of(style, canvas)
    advance = style.line_advance_at(canvas)
    middle = (len(rows) - 1) / 2.0
    blocks: list[str] = []
    offset = 0
    for index, text in enumerate(rows):
        if text.strip():
            layout = make_layout(
                text, line.start_frame, line.end_frame,
                center=(base_x, round(base_y + (index - middle) * advance)),
                ink_height=style.ink_height_at(canvas),
                width_scale=style.width_scale,
                letter_spacing_px=_letter_spacing_px(style, canvas),
                text_offset=offset,
            )
            events = build_events(layout, preset, frames, fps)
            blocks.extend(_block_of(line, style, canvas, fps, event)
                          for event in events)
        # 换行符也占一个字符，逐字高亮的下标要按它往后挪
        offset += len(text) + 1
    return blocks


def _block_of(line: SubtitleLine, style: SubtitleStyle, canvas: tuple[int, int],
              fps: Fraction, event) -> str:
    if event.raw:
        return event_block(event.layer, event.start_frame, event.end_frame, fps,
                           event.tags, event.text)
    text = rich_markup(event.text, line, style, event.char_start, canvas,
                       _base_font_size(style, canvas))
    return event_block(event.layer, event.start_frame, event.end_frame, fps,
                       _override_tags(line, style, canvas, event), text)


def _override_tags(line: SubtitleLine, style: SubtitleStyle,
                   canvas: tuple[int, int], event) -> str:
    """一行事件的覆盖标签：先定位/样式，动画标签放最后（后写的生效）。"""
    tags = [_position_tag(event), "\\an5"]
    if style.extra_tags.strip():
        tags.append(style.extra_tags.strip())
    if line.style is not None:
        # 逐行覆盖要补全套（字体/粗体/描边/阴影），只补字号/颜色会漏（审计 P1-2）
        tags.append(line_override_tags(style, canvas))
    color = line_color_tags(style)
    if color:
        tags.append(color)
    if event.tags:
        tags.append(event.tags)
    return "".join(tags)


def _position_tag(event) -> str:
    """有移动路径就用 `\\move`，否则用静态 `\\pos`（两者不能同时出现）。"""
    if event.move:
        x1, y1, x2, y2, t1, t2 = event.move
        return (f"\\move({round(x1)},{round(y1)},{round(x2)},{round(y2)},"
                f"{t1},{t2})")
    x, y = event.pos
    return f"\\pos({round(x)},{round(y)})"


def _base_font_size(style: SubtitleStyle, canvas: tuple[int, int]) -> float:
    """这一行的 ASS 字号（像素）。选字字号（size_pct）要按它换算，也要按它还原。"""
    return ass_font_size(style.ink_height_at(canvas), style.font)


def _letter_spacing_px(style: SubtitleStyle, canvas: tuple[int, int]) -> float:
    """样式字距（1080×1920 基准像素）→ 当前画布像素，和 `\\fsp` 同一口径。"""
    return style.letter_spacing * canvas[1] / REFERENCE_HEIGHT


def _center_of(style: SubtitleStyle, canvas: tuple[int, int]) -> tuple[float, float]:
    """文字最终的中心坐标（ASS 的 `\\pos` 口径）。"""
    _, _, _, _, x, y = style.scaled_values(canvas)
    return (float(x), float(y))
