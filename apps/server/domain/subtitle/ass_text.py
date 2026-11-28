"""字幕文字排版：多行、逐段颜色和 ASS 行内标签。

为什么单独一层：`ass_writer` 只负责把一行/多行拼成 Dialogue；这里只回答
“这段文字每个字该用什么颜色、换行后每行放在哪”，不碰时间轴和底框。
"""

from .metrics import ass_font_size
from .style import OPAQUE, SubtitleLine, SubtitleStyle, rgb_to_ass
from .ass_event import TEXT_LAYER, dialogue, escape_text, line_override_tags


def visual_lines(text: str) -> list[str]:
    """按真实换行拆行；空行也保留，用户可能用空行撑行距。"""
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _hit_at(items, index: int) -> dict:
    hit: dict = {}
    for item in items or ():
        start = int(item.get("start", -1))
        end = int(item.get("end", -1))
        if start <= index < end:
            hit = item
    return hit


def _color(value, fallback: str) -> str:
    text = str(value or "").strip()
    return text if text.startswith("#") and len(text) == 7 else fallback


def rich_markup(text: str, line: SubtitleLine | None, style: SubtitleStyle,
                offset: int = 0, canvas=None, base_font_size=None,
                highlights=None) -> str:
    """逐字生成 ASS 文本：颜色/描边变化时插行内标签，普通字直接转义。

    `offset` 是这段文字在整条字幕里的起始字符下标，多行时要把上一行的
    换行符也算进去，否则逐字样式会整体错位。
    `highlights` 不传就用 `line.highlight`；整行特效的文字层没有 SubtitleLine，
    直接把逐字覆盖传进来（审计 P1-4）。
    """
    items = highlights if highlights is not None else getattr(line, "highlight", ()) or ()
    base_fill = style.primary_color
    base_outline = style.outline_color
    current = (base_fill, base_outline, "00", "")
    parts: list[str] = []
    if current[0] or current[1]:
        parts.append(_tags(*current))
    for index, char in enumerate(text):
        hit = _hit_at(items, offset + index)
        # 区间结束后必须回到基础色：落回"上一个字的颜色"会让选区颜色漏满整行
        fill = _color(hit.get("color"), base_fill)
        outline = _color(hit.get("outline_color"), base_outline)
        # 这几个字由花字图接管：ASS 里设透明，避免和花字重影
        alpha = "FF" if hit.get("hidden") else "00"
        size = _size_tag(hit.get("size_pct"), canvas, base_font_size, style.font)
        if not size and current[3] and canvas and base_font_size:
            # 字号区间结束：显式写回基准字号，否则后面的字会沿用大/小字号
            size = f"\\fs{int(round(base_font_size))}"
        if (fill, outline, alpha, size) != current:
            reset = current[2] == "FF" and alpha == "00"
            current = (fill, outline, alpha, size)
            parts.append(_tags(*current, include_alpha=reset))
        parts.append(escape_text(char))
    return "".join(parts)


def _size_tag(size_pct, canvas, base_font_size, font: str | None = None) -> str:
    """选字字号 → 行内 `\\fs`；没有 canvas 信息时退回基准字号（按字体换算）。"""
    if not isinstance(size_pct, (int, float)) or isinstance(size_pct, bool):
        return ""
    if not canvas or not base_font_size:
        return ""
    ink = float(size_pct) / 100 * canvas[1]
    return f"\\fs{int(round(ass_font_size(ink, font)))}"


def _tags(fill: str | None, outline: str | None, alpha: str = "00",
          size: str = "", include_alpha: bool = False) -> str:
    tags = ""
    if fill:
        tags += f"\\c{rgb_to_ass(fill, OPAQUE)}"
    if outline:
        tags += f"\\3c{rgb_to_ass(outline, OPAQUE)}"
    if alpha != "00" or include_alpha:
        tags += f"\\alpha&H{alpha}&"
    if size:
        tags += size
    return "{" + tags + "}" if tags else ""


def multiline_events(line: SubtitleLine, style: SubtitleStyle, canvas,
                     fps, font_size: float | None = None) -> list[str]:
    """把含换行的字幕拆成每行一个 Dialogue，行距可控。

    ASS 没有跨平台可靠的行距标签，拆成多个同时间事件、各自 `\\pos` 最稳；
    行的整体中心仍按 style 的位置，上下对称展开。
    """
    lines = visual_lines(line.text)
    if len(lines) <= 1:
        return []
    x, base_y = style.center_at(canvas)
    advance = style.line_advance_at(canvas)
    middle = (len(lines) - 1) / 2.0
    events: list[str] = []
    offset = 0
    for index, text in enumerate(lines):
        y = round(base_y + (index - middle) * advance)
        tags = f"\\pos({x},{y})\\an5"
        if line.style is not None:
            # 逐行样式覆盖：字体/粗体/描边/阴影/字距/字号都要补行内标签，
            # 否则多行字幕只有第一行（其实是 Style）生效（审计 P1-2）。
            tags += line_override_tags(style, canvas)
        elif font_size:
            tags += f"\\fs{int(round(font_size))}"
        if style.extra_tags.strip():
            tags += style.extra_tags.strip()
        markup = rich_markup(text, line, style, offset, canvas, font_size)
        events.append(dialogue(TEXT_LAYER, line.start_frame, line.end_frame,
                               fps, "{" + tags + "}", markup))
        offset += len(text) + 1
    return events
