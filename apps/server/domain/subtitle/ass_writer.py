"""生成 ASS 字幕文件。

ASS 是 libass 的原生格式，描边、阴影、定位、逐字动画、入场动画它都原生支持，
这些用 drawtext 都做不好。所以字幕一律走 ASS。

格式细节都实测过，见 docs/ENV_VERIFIED.md。

⚠️ **时间单位有两种，别混**：Dialogue 的起止时间是**厘秒**，
而 `\\t` / `\\move` 的时间参数是**毫秒**（混了动画会快 10 倍，
见 `animation_tags.py` 的注释）。

底框（矢量圆角矩形）在 `ass_box.py`，带动画的事件在 `ass_animated.py`，
单条事件的拼装在 `ass_event.py` —— 原来的 285 行已经放不下这些了。
"""

from dataclasses import dataclass
from fractions import Fraction

from .ass_animated import animated_blocks
from .ass_box import build_box_event, build_box_events, build_box_path
from .ass_text import multiline_events, rich_markup, visual_lines
from .ass_event import (
    STYLE_NAME,
    TEXT_LAYER,
    AssError,
    dialogue,
    escape_text,
    event_block,
    frame_to_ass_time,
    line_color_tags,
    line_override_tags,
)
from .fonts import resolve_font
from .metrics import ass_font_size
from .style import (
    ALIGN_MIDDLE,
    SubtitleLine,
    SubtitleStyle,
    merge_line_style,
    rgb_to_ass,
)

SCRIPT_INFO = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
"""

STYLE_FORMAT = (
    "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,"
    "OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,"
    "ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,"
    "Alignment,MarginL,MarginR,MarginV,Encoding"
)

EVENT_FORMAT = "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text"

#: 这个模块同时也是"旧地址"：__init__ 和测试都按这些名字 import。
#: 拆文件之后不能让人改 import 路径，所以显式写出来。
__all__ = [
    "AssDocument",
    "AssError",
    "STYLE_NAME",
    "build",
    "build_box_event",
    "build_box_path",
    "build_event_line",
    "build_style_line",
    "escape_text",
    "frame_to_ass_time",
]


@dataclass(frozen=True)
class AssDocument:
    content: str
    style_name: str = STYLE_NAME

    def save(self, path) -> None:
        from pathlib import Path

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        # 必须用无 BOM 的 UTF-8 —— 带 BOM 会让 libass 认不出第一行
        target.write_text(self.content, encoding="utf-8", newline="\n")


def build_style_line(style: SubtitleStyle, canvas: tuple[int, int]) -> str:
    """拼一行 Style 定义。

    Alignment 固定为 5（正中锚点）—— 位置全部靠逐行的 \\pos() 决定，
    不用 Style 的 MarginV（那个跟对齐方式纠缠，语义不稳）。

    字号 / 描边 / 横向缩放都走 scaled_values()，它负责把 1080×1920 基准
    换算成实际画布上的值。ScaleX 是剪映对字的横向加宽（实测 1.08 倍）。

    字体名要过 resolve_font()：用户填的是"特黑体"这种好认的名字，
    而 libass 是按字体文件内部的家族名找字的，两者不一样。

    **BorderStyle 固定 1（描边+阴影）**：底框不再交给 libass 的 BorderStyle=3，
    那种只能画直角，做不了圆角。底框改成单独一条 Layer 0 的矢量矩形
    （见 ass_box.build_box_event），BackColour 只留给阴影用。
    """
    primary = rgb_to_ass(style.primary_color, 0)
    outline = rgb_to_ass(style.outline_color, 0)
    box_color = (rgb_to_ass(style.box_color, style.box_alpha) if style.opaque_box
                 else rgb_to_ass("#000000", 255))   # 不开底框就完全透明

    font_size, outline_width, scale_x, spacing, _, _ = style.scaled_values(canvas)

    return (
        f"Style: {STYLE_NAME},{resolve_font(style.font)},{font_size},"
        f"{primary},&H000000FF,{outline},{box_color},"
        f"{-1 if style.bold else 0},0,0,0,"
        f"{scale_x},100,{spacing},0,"
        f"1,{outline_width:.1f},{style.shadow_depth},"
        f"{ALIGN_MIDDLE},0,0,0,1"
    )


def build_event_line(line: SubtitleLine, style: SubtitleStyle, fps: Fraction,
                     canvas: tuple[int, int],
                     font_size: float | None = None) -> str:
    """拼一行文字 Dialogue（Layer 1，压在底框上面）。

    定位靠行内的 {\\pos(x,y)\\an5} 标签，不依赖 Style 的 MarginV
    （两者同名会打架，实测过）。
    逐行样式覆盖时补全套行内标签（`\\fn/\\b/\\bord/\\shad/\\fs…`）——
    只补字号/颜色会漏掉字体、粗体、描边、阴影（审计 P1-2）。
    """
    tags = [style.position_tag(canvas)]
    if style.extra_tags.strip():
        tags.append(style.extra_tags.strip())
    if line.style is not None:
        tags.append(line_override_tags(style, canvas))
    overrides = "{" + "".join(tags) + "}"
    color = line_color_tags(style)
    if color:
        overrides += f"{{{color}}}"
    base_font = font_size or style.scaled_values(canvas)[0]
    return dialogue(TEXT_LAYER, line.start_frame, line.end_frame, fps,
                    overrides, rich_markup(line.text, line, style, 0, canvas, base_font))


def build(lines: list[SubtitleLine], style: SubtitleStyle,
          canvas: tuple[int, int], fps: Fraction,
          catalog=None) -> AssDocument:
    """把字幕行和样式拼成一份完整的 ASS。

    `catalog` 是动画预设表（`animation_presets.AnimationCatalog`）。给了它、
    且某行带 `animation` 时，那一行会展开成带动画的多条事件；不给就是老行为。
    """
    width, height = canvas
    if width <= 0 or height <= 0:
        raise AssError(f"画布尺寸不对：{width}x{height}")

    blocks = [
        SCRIPT_INFO.format(width=width, height=height),
        "[V4+ Styles]\n" + STYLE_FORMAT + "\n" + build_style_line(style, canvas),
        "[Events]\n" + EVENT_FORMAT,
    ]

    for line in sorted(lines, key=lambda item: item.start_frame):
        _check_times(line)
        effective = merge_line_style(line.style or style, line)
        # 底框按每个视觉行各画一个（多行也不再整块消失）
        blocks.extend(build_box_events(line, effective, fps, canvas, event_block))
        if catalog is not None and line.animation is not None and not line.animation.is_none:
            blocks.extend(animated_blocks(line, effective, canvas, fps, catalog))
            continue
        font_size = (ass_font_size(effective.ink_height_at(canvas), effective.font)
                     if line.style is not None else None)
        if len(visual_lines(line.text)) > 1:
            blocks.extend(multiline_events(line, effective, canvas, fps,
                                           font_size=font_size))
            continue
        blocks.append(build_event_line(line, effective, fps, canvas,
                                       font_size=font_size))

    return AssDocument(content="\n".join(blocks) + "\n")


def _check_times(line: SubtitleLine) -> None:
    """起止时间反了要当场报错 —— 带动画的行不走 dialogue()，所以在这里统一拦。"""
    if line.start_frame >= line.end_frame:
        raise AssError(f"字幕起止时间反了：{line.start_frame} → {line.end_frame}")
