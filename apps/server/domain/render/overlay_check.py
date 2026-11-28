"""导出前预检：字幕会不会压到角标/警示语。

为什么单独一个纯函数：角标位置是固定的（用户拍板不移动），字幕位置是用户能调的，
所以只能在导出前算一次「谁压谁」，撞了就拦住并说清楚是哪一条、哪一秒 ——
不能等成片出来才发现左下角一行字被警示语盖住。

只算**被空镜替换的区间**里的字幕：角标也只在这些区间显示，区间外的原片字幕
跟这次叠的东西没关系。
"""

from dataclasses import dataclass

from ..subtitle.style import SubtitleStyle
from ..subtitle.style_spec import style_for_render
from ..subtitle.style_template import StyleTemplate
from ..subtitle.text_width import text_width_px
from .subtitle_track import subtitle_lines_of
from ..timeline.timecode import frame_to_sec

#: 字幕块高度 = 墨迹高 × 这个系数（含描边和一点余量）。
#: 实测字幕块比墨迹高约 1.1 倍，取 1.15 保守一点，宁可多报也别漏报。
LINE_HEIGHT_RATIO = 1.15

#: 画布宽高比和 9:16 差多少就提醒角标会被拉伸。
ASPECT_TOLERANCE = 0.02


@dataclass(frozen=True)
class OverlayBox:
    """一张角标的内容包围盒，按画面宽高归一化到 0~1。"""

    key: str
    label: str
    x0: float
    y0: float
    x1: float
    y1: float


def check_overlays(timeline, canvas: tuple[int, int],
                   boxes: list[OverlayBox],
                   fallback_style: SubtitleStyle | None = None
                   ) -> tuple[list[str], list[str]]:
    """返回 (拦下的问题, 提醒)。问题非空时不许导出。

    fallback_style 是没存工程样式时用的全局模板（和渲染同一条回退链），
    这样预检和真正烧出来的字幕尺寸是同一套数。
    """
    if not boxes:
        return [], []

    style, style_warning = style_for_render(
        timeline, canvas, fallback_style or StyleTemplate().to_style())
    warnings = [style_warning] if style_warning else []
    warnings += _aspect_warnings(canvas)

    problems: list[str] = []
    lines = subtitle_lines_of(timeline)
    for index, line in enumerate(lines, start=1):
        if not _in_replaced_range(timeline, line):
            continue
        bbox = _line_bbox(line.text, style, canvas)
        for box in boxes:
            if _intersects(bbox, box, canvas):
                problems.append(_message(index, line, box, timeline.fps))
    return problems, warnings


def _in_replaced_range(timeline, line) -> bool:
    return any(broll.start_frame < line.end_frame and line.start_frame < broll.end_frame
               for broll in timeline.brolls_sorted())


def _line_bbox(text: str, style: SubtitleStyle,
               canvas: tuple[int, int]) -> tuple[float, float, float, float]:
    """一行字幕在画面上的矩形（左、上、右、下）。"""
    _, _, scale_x, spacing, cx, cy = style.scaled_values(canvas)
    ink = style.ink_height_at(canvas)
    width = text_width_px(text, ink) * (scale_x / 100)
    width += spacing * max(len(text) - 1, 0)
    height = ink * LINE_HEIGHT_RATIO
    return (cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2)


def _intersects(bbox, box: OverlayBox, canvas: tuple[int, int]) -> bool:
    width, height = canvas
    left, top = box.x0 * width, box.y0 * height
    right, bottom = box.x1 * width, box.y1 * height
    return not (bbox[2] <= left or bbox[0] >= right
                or bbox[3] <= top or bbox[1] >= bottom)


def _message(index: int, line, box: OverlayBox, fps) -> str:
    start = _timecode(line.start_frame, fps)
    end = _timecode(line.end_frame, fps)
    return (f"第 {index} 条字幕（{start}–{end}）会压到{box.label}，"
            f"请把字幕位置往上方调一点，或把这句断短一些")


def _timecode(frame: int, fps) -> str:
    seconds = float(frame_to_sec(frame, fps))
    return f"{int(seconds) // 60:02d}:{seconds % 60:05.2f}"


def _aspect_warnings(canvas: tuple[int, int]) -> list[str]:
    """角标是 9:16 整画布图，画布比例差太多会被拉伸。只提醒，不拦。"""
    width, height = canvas
    if height <= 0:
        return []
    ratio = width / height
    target = 9 / 16
    if abs(ratio - target) <= ASPECT_TOLERANCE:
        return []
    return [f"画布不是 9:16（{width}×{height}），角标和警示语会被拉伸，"
            f"建议用竖屏尺寸导出"]
