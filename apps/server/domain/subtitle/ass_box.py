"""字幕底框：一条 Layer 0 的矢量圆角矩形。

为什么不用 libass 的 `BorderStyle=3`：那种只能画直角，做不了圆角。
所以底框自己画：坐标从 (0,0) 画到 (宽,高)，配合 `\\an5` 让图形包围盒的
中心落在文字锚点上 —— 这样底框和文字用同一个 `\\pos`，天然居中。

从 `ass_writer.py` 拆出来是为了给动画标签腾地方（AGENTS.md 的 300 行红线）。
"""

from fractions import Fraction

from .ass_event import BOX_LAYER
from .ass_text import visual_lines
from .style import SubtitleLine, SubtitleStyle, ass_vector_color
from .text_width import box_metrics

#: 三次贝塞尔近似 1/4 圆弧的控制点系数：4/3 × tan(22.5°) ≈ 0.5523
_ARC_RATIO = 0.5523


def build_box_event(line: SubtitleLine, style: SubtitleStyle, fps: Fraction,
                    canvas: tuple[int, int], dialogue_of) -> str | None:
    """底框事件；不开底框返回 None。

    `dialogue_of` 是"拼一条 Dialogue 行"的函数（ass_writer 传进来）——
    拆文件之后不能互相 import 顶层，用参数把拼行的事交回去。
    """
    events = build_box_events(line, style, fps, canvas, dialogue_of)
    return events[0] if events else None


def build_box_events(line: SubtitleLine, style: SubtitleStyle, fps: Fraction,
                     canvas: tuple[int, int], dialogue_of) -> list[str]:
    """一行字幕的底框事件；多行字幕**每个视觉行各画一个框**。

    以前多行直接不画框（一个框盖两行会错位），用户看到的是"底框没了"；
    现在按 `multiline_events` 同一套行距/y 公式逐行画，框宽也只按那一行算（审计 P2-6）。
    """
    if not style.opaque_box:
        return []
    _, _, scale_x, spacing, x, base_y = style.scaled_values(canvas)
    ink_height = style.ink_height_at(canvas)
    radius = style.box_radius_at(canvas)
    rows = visual_lines(line.text)
    advance = style.line_advance_at(canvas)
    middle = (len(rows) - 1) / 2.0
    events: list[str] = []
    for index, text in enumerate(rows):
        if not text.strip():
            continue
        y = round(base_y + (index - middle) * advance)
        box = box_metrics(text, ink_height, scale_x / 100, spacing, radius)
        tags = (f"\\pos({x},{y})\\an5\\p1\\bord0\\shad0\\fscx100"
                f"\\1c{ass_vector_color(style.box_color)}&"
                f"\\1a&H{style.box_alpha:02X}&")
        path = build_box_path(box.width, box.height, box.radius)
        events.append(dialogue_of(BOX_LAYER, line.start_frame, line.end_frame,
                                  fps, tags, path))
    return events


def build_box_path(width: float, height: float, radius: float) -> str:
    """圆角矩形的 ASS 矢量路径（坐标从 (0,0) 到 (宽,高)，`\\an5` 负责居中）。

    ⚠️ 坐标不能写负数：实测 libass 算矢量图包围盒时会把负数部分算错，
    图形会整个偏到屏幕外。所以统一从 (0,0) 往右下画，靠 `\\an5` 居中。
    半径 0 就是纯直角矩形；否则四个角各用一段三次贝塞尔画 1/4 圆弧。
    """
    r = min(max(radius, 0.0), width / 2, height / 2)
    if r <= 0:
        return (f"m 0 0 l {_coord(width)} 0 "
                f"l {_coord(width)} {_coord(height)} l 0 {_coord(height)}")
    k = r * _ARC_RATIO
    return (
        f"m {_coord(r)} 0 l {_coord(width - r)} 0 "
        f"b {_coord(width - r + k)} 0 {_coord(width)} {_coord(r - k)} "
        f"{_coord(width)} {_coord(r)} "
        f"l {_coord(width)} {_coord(height - r)} "
        f"b {_coord(width)} {_coord(height - r + k)} "
        f"{_coord(width - r + k)} {_coord(height)} "
        f"{_coord(width - r)} {_coord(height)} "
        f"l {_coord(r)} {_coord(height)} "
        f"b {_coord(r - k)} {_coord(height)} 0 {_coord(height - r + k)} "
        f"0 {_coord(height - r)} "
        f"l 0 {_coord(r)} "
        f"b 0 {_coord(r - k)} {_coord(r - k)} 0 {_coord(r)} 0"
    )


def _coord(value: float) -> str:
    """矢量路径的坐标：保留一位小数（libass 内部是 26.6 定点，够用）。"""
    return f"{value:.1f}"
