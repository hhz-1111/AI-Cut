"""动画的"几何 + 事件"数据结构（纯数据，不生成标签）。

拆出来的原因：`animation_tags.py` 要同时管"一行字在哪、几个字、事件是什么"和
"关键帧怎么变成 ASS 标签"，还要塞下粒子，很快就过 300 行红线（AGENTS.md §2.2）。
这里只放数据类和几何计算；标签在 animation_tags，粒子在 animation_particles。

实测过的坑：ASS 的 `\\t` 只做线性插值（libass 不认任意缓动）→ 用多段 `\\t` 逼近贝塞尔；
`\\move` 只能一次直线运动，多段路径要拆成首尾相接的几条事件。
"""

from dataclasses import dataclass

from .text_width import char_ratio


@dataclass(frozen=True)
class CellEvent:
    """一条 ASS 事件要做的事。

    `pos` 和 `move` 二选一：有 `move` 就渲染 `\\move(...)`，否则用 `\\pos(...)`。
    """

    text: str
    start_frame: int
    end_frame: int
    #: 除位置外的动画标签（`\\alpha`、`\\t`、`\\blur`、`\\clip`…）。空串 = 静态
    tags: str = ""
    #: 静态位置（文字中心，画布像素）
    pos: tuple[float, float] | None = None
    #: `\\move` 参数 (x1, y1, x2, y2, t1_cs, t2_cs)；t 相对事件开始
    move: tuple[float, float, float, float, int, int] | None = None
    #: ASS 图层：文字 1，粒子 0（在字下面）
    layer: int = 1
    #: True = `tags` 和 `text` 已经拼好了（粒子/图形），不再套字幕样式、不再转义
    raw: bool = False
    #: 这段文字在**整条字幕**里的起始字符下标（逐字高亮/选字花字要按它查区间）
    char_start: int = 0


@dataclass(frozen=True)
class CellLayout:
    """一行字幕的几何信息（画布像素）。"""

    text: str
    start_frame: int
    end_frame: int
    center_x: float
    center_y: float
    #: 这一行在当前画布上的字墨迹高（像素）
    ink_height: float
    #: 字幕样式里的横向加宽（ASS 的 ScaleX / 100）
    width_scale: float = 1.0
    #: 行样式里的字距（画布像素，就是 ASS 的 Spacing）。逐字事件各画各的字，
    #: 字距不会自动生效，必须在算每个字中心时自己加上（审计 §2.3）。
    letter_spacing_px: float = 0.0
    #: 这段文字在整条字幕里的起始字符下标；多行时第二行要把换行符算进去
    text_offset: int = 0
    #: 逐字时每个字的中心 x；整句动画不需要
    char_centers: tuple[float, ...] | None = None

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame

    @property
    def text_width(self) -> float:
        """整行墨迹宽度（像素，含字距），粒子散布/擦除框要用它。"""
        return line_width(self.text, self.ink_height, self.width_scale,
                          self.letter_spacing_px)


def line_width(text: str, ink_height: float, width_scale: float = 1.0,
               letter_spacing_px: float = 0.0) -> float:
    """整行墨迹宽度（像素）：字宽之和 + 字距 × 间隔数（和 ASS 的 Spacing 同口径）。"""
    body = sum(char_ratio(char) for char in text) * ink_height * width_scale
    return body + letter_spacing_px * max(len(text) - 1, 0)


def make_layout(text: str, start_frame: int, end_frame: int,
                center: tuple[float, float], ink_height: float,
                width_scale: float = 1.0,
                letter_spacing_px: float = 0.0,
                text_offset: int = 0) -> CellLayout:
    """造一份行布局（顺手算好逐字中心，渲染/测试都用它）。"""
    return CellLayout(
        text=text,
        start_frame=start_frame,
        end_frame=end_frame,
        center_x=center[0],
        center_y=center[1],
        ink_height=ink_height,
        width_scale=width_scale,
        letter_spacing_px=letter_spacing_px,
        text_offset=text_offset,
        char_centers=char_centers(text, center[0], ink_height, width_scale,
                                  letter_spacing_px),
    )


def cell_windows(text: str, start_frame: int, frames: int,
                 preset, line_frames: int | None = None) -> list[tuple[str, int, int]]:
    """每个"动起来的最小单位"的（字, 起始帧, 动画帧数）。

    整句预设 = 一个包住全句的窗口；逐字预设 = 每个字一个窗口、起点按 `spread` 错开。
    `line_frames` 给了就按"本行还剩多少帧"夹窗口：两个 round 各向上取整时，
    最后一个字会比设定多 1 帧（审计 §2.5），拖满整行就会画到下一行去。
    花字逐字动画也要用这套节奏，所以抽成公开函数，别两边各写一份。
    """
    if frames <= 0 or not text:
        return []
    if not preset.is_per_char or len(text) <= 1:
        return [(text, start_frame, frames)]
    per_char = preset.per_char
    count = len(text)
    windows: list[tuple[str, int, int]] = []
    for index, char in enumerate(text):
        offset = round(per_char.spread * index / max(count - 1, 1) * frames)
        anim = max(1, round(per_char.char_ratio * frames))
        if line_frames is not None:
            offset = min(offset, max(line_frames - 1, 0))
            anim = max(1, min(anim, line_frames - offset))
        windows.append((char, start_frame + offset, anim))
    return windows


def char_centers(text: str, center_x: float, ink_height: float,
                 width_scale: float = 1.0,
                 letter_spacing_px: float = 0.0) -> tuple[float, ...]:
    """每个字的中心 x：按实测字宽累加（含字距），整体以 `center_x` 居中。"""
    widths = [char_ratio(char) * ink_height * width_scale for char in text]
    cursor = center_x - line_width(text, ink_height, width_scale,
                                   letter_spacing_px) / 2
    centers: list[float] = []
    for width in widths:
        centers.append(cursor + width / 2)
        cursor += width + letter_spacing_px
    return tuple(centers)
