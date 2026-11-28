"""ASS 单条事件的拼装：时间格式、文字转义、颜色标签、Dialogue 行。

为什么从 `ass_writer.py` 拆出来：现在有三个地方要拼事件（普通字幕、底框、
带动画的事件）。放在 ass_writer 里会形成循环 import，也会把文件撑过 300 行。

格式细节都实测过，见 docs/ENV_VERIFIED.md。
"""

from fractions import Fraction

from .fonts import resolve_font
from .style import OPAQUE, SubtitleStyle, rgb_to_ass

#: 字幕样式名。整份 ASS 只有这一个 Style，逐行差异全走行内标签。
STYLE_NAME = "Cut"

#: 图层号：数字大的画在上面。底框必须比文字低一层，才能垫在字后面。
BOX_LAYER = 0
TEXT_LAYER = 1

#: ASS 只有百分之一秒的精度，帧号换算要四舍五入到厘秒
CENTISECONDS = 100


class AssError(ValueError):
    """ASS 生成失败。消息要说人话。"""


def frame_to_ass_time(frame: int, fps: Fraction) -> str:
    """帧号 → ASS 时间 "H:MM:SS.cc"。

    注意 cc 是百分之一秒，不是帧。写错的话字幕会跑偏。
    """
    if fps <= 0:
        raise AssError("帧率必须大于 0")

    total_cs = int(round(frame * CENTISECONDS / float(fps)))
    centis = total_cs % CENTISECONDS
    seconds = total_cs // CENTISECONDS % 60
    minutes = total_cs // (CENTISECONDS * 60) % 60
    hours = total_cs // (CENTISECONDS * 3600)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def escape_text(text: str) -> str:
    r"""把用户文字里的 ASS 控制字符转义。

    不转义的话，用户打出 "{\an7}" 或 "\N" 会把排版搞乱。
    ASS 的转义规则比较怪：{ 变 \{，} 变 \}，反斜杠变 \\
    """
    escaped = text.replace("\\", "\\\\")
    escaped = escaped.replace("{", "\\{").replace("}", "\\}")
    return escaped.replace("\r\n", "\\N").replace("\n", "\\N")


def dialogue(layer: int, start_frame: int, end_frame: int, fps: Fraction,
             overrides: str, text: str) -> str:
    """拼一条 Dialogue 行。`overrides` 是已经拼好的若干 `{...}` 块。

    起止时间反了要当场报错 —— 不报的话 libass 会静默丢掉这条字幕。
    """
    if start_frame >= end_frame:
        raise AssError(f"字幕起止时间反了：{start_frame} → {end_frame}")
    return (f"Dialogue: {layer},{frame_to_ass_time(start_frame, fps)},"
            f"{frame_to_ass_time(end_frame, fps)},{STYLE_NAME},,0,0,0,,"
            f"{overrides}{text}")


def event_block(layer: int, start_frame: int, end_frame: int, fps: Fraction,
                tags: str, text: str) -> str:
    """一条只有一个覆盖块的普通事件。`tags` 不带花括号。"""
    return dialogue(layer, start_frame, end_frame, fps, f"{{{tags}}}", text)


def line_color_tags(style: SubtitleStyle) -> str:
    """这一行的填充色和描边色（行内标签，不带花括号）。

    用行内标签而不是多定义几个 Style：颜色是按行变的，
    给每种颜色都建一个 Style 会让文件难读；行内标签优先级更高，也好排查。
    """
    tags = ""
    if style.primary_color:
        tags += f"\\c{rgb_to_ass(style.primary_color, OPAQUE)}"
    if style.outline_color:
        tags += f"\\3c{rgb_to_ass(style.outline_color, OPAQUE)}"
    return tags


def line_override_tags(style: SubtitleStyle, canvas: tuple[int, int]) -> str:
    """逐行样式覆盖的行内标签：横向加宽/字距/字号/字体/粗体/描边/阴影。

    整份 ASS 只有一条 Style，逐行差异只能靠行内标签；这里的口径必须和
    `ass_writer.build_style_line` 一致（描边用画布像素、阴影沿用 Style 的基准像素），
    否则用户只改一个字段、别的字段会跟着跳（审计 P1-2）。
    字体要走 `resolve_font`：用户填的是"特黑体"这种好认的名字，
    libass 认的是字体文件里的内部家族名。
    """
    font_size, outline, _, spacing, _, _ = style.scaled_values(canvas)
    return (f"\\fscx{int(round(style.width_scale * 100))}"
            f"\\fsp{spacing:.1f}"
            f"\\fs{round(font_size)}"
            f"\\fn{resolve_font(style.font)}"
            f"\\b{1 if style.bold else 0}"
            f"\\bord{outline:.1f}"
            f"\\shad{style.shadow_depth:g}")
