"""字幕样式定义，以及 RGB → ASS 颜色码的转换。

**最重要的坑：ASS 颜色是 &HAABBGGRR，不是 RGB。**
实测证据（`scripts/probe_ass_color.py`）：
    &H00FF0000 烧出来是蓝色 —— 如果按 RGB 解释它该是绿色。
所以从 RGB 转过去必须把字节反过来。

位置换算也在这里，因为它是纯数学，跟 ffmpeg 无关，能单独测。
"""

import re
from dataclasses import dataclass, field, replace

from .animation_spec import AnimationSpec
from .fonts import DEFAULT_FONT
from .huazi_style import HuaziStyle
from .metrics import DEFAULT_WIDTH_SCALE, REFERENCE_HEIGHT, ass_font_size, scale_factor

#: 默认字高（像素，基准画布 1080×1920 下）。
#: 实测标定：720p 上 Fontsize 94 ↔ 墨迹高 56px，反推基准画布上的墨迹高 = 84。
#: ⚠️ 这个数**必须跟 style_template 的换算一致**，两处都算 720p 出 94：
#:      · style.py 默认值 → size=84 → 720p Fontsize 94
#:      · StyleTemplate   → 同一套基准画布墨迹高
#:    有单测同时盯这两条路，改一处漏另一处会被抓到。
DEFAULT_INK_HEIGHT = 84.0

#: 描边粗细（像素，基准画布下）。
#: 原片实测：720p 下 5.5px。基准画布是 1080p = 720p 的 1.5 倍，所以写 8.25。
DEFAULT_OUTLINE_WIDTH = 8.25

#: 默认填充色。**白色** —— 用「渲染掩码 + 众数色」量了素材里多条字幕，
#: 众数都是纯白 (255,255,255)，重复上万次；金色只出现在少数几行。
#: 之前默认设成金色是错的（那是按"最亮像素"量的，把背景也算进去了）。
DEFAULT_PRIMARY_COLOR = "#FFFFFF"

#: 剪映里那种金色，少数行会用。要复刻原片时逐行指定。
#: 默认描边颜色。剪映用的是纯黑。
DEFAULT_OUTLINE_COLOR = "#000000"

#: 默认垂直中心（基准画布 1080×1920 下）。
#: 原片实测：720p 下中心在第 901 行，换算到 1080p 基准就是 1347。
REFERENCE_Y = 1347


# ASS 的 Alignment：1-3 底部，4-6 中部，7-9 顶部；数字本身是"左/中/右"
#
# ⚠️ 定位只能用"底部对齐 + MarginV"这一种组合。实测结论：
#   · align=5（中部）时 MarginV 完全无效，文字永远在正中，调不动
#   · align=2 时 MarginV 是"文字框底边距画面底部的距离"，改它就能移动文字
# 见 docs/ENV_VERIFIED.md
ALIGN_BOTTOM = 2
ALIGN_MIDDLE = 5
ALIGN_TOP = 8

# 透明度：ASS 里 0 = 完全不透明，255 = 完全透明
OPAQUE = 0

RGB_PATTERN = re.compile(r"^#?([0-9a-fA-F]{6})$")


def rgb_to_ass(rgb: str, alpha: int = OPAQUE) -> str:
    """把 "#RRGGBB" 转成 ASS 的 &HAABBGGRR。

    ASS 的字节顺序是 A(透明度) B G R —— 注意 R 在最右边。
    这是 libass 的历史遗留，写错的话颜色会整个反掉（红变蓝）。
    """
    if not 0 <= alpha <= 255:
        raise ValueError(f"透明度要在 0-255 之间，收到 {alpha}")
    return f"&H{alpha:02X}{_bgr_of(rgb)}"


def ass_vector_color(rgb: str) -> str:
    """矢量绘制里的填充色 `&HBBGGRR&`：不带透明度。

    矢量绘制（`\\p1`）的颜色用 `\\1c`，透明度要单独用 `\\1a` 写；
    两个都塞进颜色码里的话 libass 谁先谁后会打架，分开写最稳。
    """
    return f"&H{_bgr_of(rgb)}"


def _bgr_of(rgb: str) -> str:
    """把 "#RRGGBB" 转成 BGR 顺序的六位十六进制。"""
    match = RGB_PATTERN.match(rgb.strip())
    if not match:
        raise ValueError(f"颜色要写成 #RRGGBB 的形式，收到 {rgb!r}")

    hex_value = match.group(1).upper()
    red, green, blue = hex_value[0:2], hex_value[2:4], hex_value[4:6]
    return f"{blue}{green}{red}"


@dataclass(frozen=True)
class SubtitleStyle:
    """一条字幕长什么样。

    **所有数值都以 1080×1920 为基准**，换画布时自动等比缩放。
    720p / 1080p 只要填同一套数字，出来的画面完全一致。

    size 是**汉字墨迹高度（像素）**，不是剪映 UI 里那个字号 ——
    那个数字和 ASS 的度量对不上，换算见 metrics.py（实测标定）。
    x / y 是**文字中心的像素坐标**，原点在画面左上角，y 轴向下。
        x=None → 水平居中；y=None → 用原片实测的 70.4% 高度。
    """

    font: str = DEFAULT_FONT
    size: float = DEFAULT_INK_HEIGHT
    primary_color: str = DEFAULT_PRIMARY_COLOR
    outline_color: str = "#000000"
    outline_width: float = DEFAULT_OUTLINE_WIDTH
    shadow_depth: float = 0.0
    bold: bool = True
    align: int = ALIGN_BOTTOM
    x: float | None = None
    y: float | None = None
    margin_side_ratio: float = 0.05
    letter_spacing: float = 0.0
    line_spacing: float | None = None
    width_scale: float = DEFAULT_WIDTH_SCALE
    opaque_box: bool = False
    box_color: str = "#000000"
    box_alpha: int = 128
    #: 底框圆角半径（基准画布像素）。0 = 直角。
    #: 它是按**字墨迹高**的比例给的（不是按画面高度），换字号时圆角观感不变。
    box_radius: float = 0.0
    extra_tags: str = ""

    def scaled_values(self, canvas: tuple[int, int]) -> tuple:
        """把基准画布下的数值，换算到实际画布上。

        返回 (Fontsize, 描边, ScaleX, 字距, x, y)。
        用 Fraction 算比例，避免浮点漂 —— 见 AGENTS.md 技术底线。
        """
        _, height = canvas
        factor = self._factor(canvas)
        ink_height = self.size * factor
        return (
            # 字号按**这个字体的**「墨迹高/字号」系数换算，换字体不会整片变大变小
            round(ass_font_size(ink_height, self.font)),
            self.outline_width * factor,
            round(self.width_scale * 100),
            self.letter_spacing * factor,
            self._x_at(canvas, factor),
            self._y_at(height, factor),
        )

    def ink_height_at(self, canvas: tuple[int, int]) -> float:
        """这个画布上"字墨迹高"是多少像素。

        底框的尺寸都按它算（而不是按画面高度），这样换字号时框和字的比例不变。
        """
        return self.size * self._factor(canvas)

    def box_radius_at(self, canvas: tuple[int, int]) -> float:
        """底框圆角半径换到实际画布（像素）。"""
        return self.box_radius * self._factor(canvas)

    def _factor(self, canvas: tuple[int, int]) -> float:
        """基准画布（1920 高）→ 实际画布的高度缩放比。"""
        return float(scale_factor(REFERENCE_HEIGHT, canvas[1]))

    def _x_at(self, canvas: tuple[int, int], factor: float) -> int:
        width, _ = canvas
        if self.x is None:
            return round(width / 2)
        return round(self.x * factor)

    def _y_at(self, height: int, factor: float) -> int:
        # 实测原片垂直中心在 720p 下是 901，换算到 1080p 基准就是 1347
        if self.y is None:
            return round(REFERENCE_Y * factor)
        return round(self.y * factor)

    def scale_for(self, from_height: int, to_height: int) -> "SubtitleStyle":
        """画布高度变了，把字高、坐标这些像素值等比换算。"""
        factor = float(scale_factor(from_height, to_height))

        def px(value):
            return None if value is None else value * factor

        return SubtitleStyle(
            **{
                **self.__dict__,
                "size": self.size * factor,
                "outline_width": self.outline_width * factor,
                "x": px(self.x),
                "y": px(self.y),
                "shadow_depth": self.shadow_depth * factor,
                "letter_spacing": self.letter_spacing * factor,
                "box_radius": self.box_radius * factor,
                "line_spacing": px(self.line_spacing),
            }
        )

    def position_tag(self, canvas: tuple[int, int]) -> str:
        r"""生成定位标签 {\pos(x,y)\an5}。

        为什么不用 MarginV：实测发现它的语义跟对齐方式、字号纠缠在一起，
        还跟 Dialogue 行里的同名参数打架，推不准。
        \pos(x,y) 是绝对坐标，锚点由 \an5（正中）决定，语义明确。
        实测偏差 2 像素（抗锯齿边缘），见 docs/ENV_VERIFIED.md。
        """
        x, y = self.center_at(canvas)
        return f"\\pos({x},{y})\\an5"

    def center_at(self, canvas: tuple[int, int], y_offset: float = 0.0) -> tuple[int, int]:
        """文字中心坐标；多行按行偏移。"""
        _, _, _, _, x, y = self.scaled_values(canvas)
        return x, round(y + y_offset)

    def line_advance_at(self, canvas: tuple[int, int]) -> float:
        """多行字幕的行距（像素）：一行墨迹高 + 额外行距。

        `line_spacing` 存的是**基准画布像素**（1080×1920 那套），必须按画布缩放：
        720p 工程里 10% 的行距应该是 128px，不是 192px（审计 P1-5）。
        """
        extra = (self.line_spacing or 0.0) * self._factor(canvas)
        return self.ink_height_at(canvas) * 1.35 + extra

    def margin_side(self, canvas_width: int) -> int:
        return round(canvas_width * self.margin_side_ratio)


@dataclass(frozen=True)
class SubtitleLine:
    """一条要烧上去的字幕。帧号是半开区间 [start_frame, end_frame)。"""

    start_frame: int
    end_frame: int
    text: str
    #: 草稿里的行 id；预览把花字图退回 ASS 时要按它认行（不是渲染必需）。
    line_id: str = ""
    style: SubtitleStyle | None = None
    color: str | None = None
    outline_color: str | None = None
    #: 这一行的入场动画；None = 不加。帧数在这里已经是"夹过时长"的最终值
    animation: AnimationSpec | None = None
    #: 这一行套的花字样式；None = 普通字幕。花字行不写进 ASS，由 PNG 层负责
    huazi: HuaziStyle | None = None
    #: 逐字/逐段的颜色覆盖：{start,end,color?,outline_color?}，start/end 是字符下标（半开）。
    #: 带 huazi 的段：这几个字由花字图接管，ASS 里要设成透明。
    highlight: tuple[dict, ...] = ()
    #: 只给选中几个字套的花字：{start,end,huazi: HuaziStyle}（整行花字 huazi 优先）
    huazi_ranges: tuple[dict, ...] = ()
    #: 这一行是用户手调过样式的（style_override._manual）：自动缩字/归中都不能改它。
    manual_style: bool = False

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame


def merge_line_style(base: SubtitleStyle, line: "SubtitleLine") -> SubtitleStyle:
    """把某一行的颜色覆盖合并进基础样式。

    为什么要逐行配色：剪映同一条片子里不同字幕行会用不同颜色
    （实测这条片子主体是白字，少数行是金色）。
    只靠一个全局样式复刻不出来。
    """
    overrides = {}
    if line.color is not None:
        overrides["primary_color"] = line.color
    if line.outline_color is not None:
        overrides["outline_color"] = line.outline_color
    if not overrides:
        return base
    return replace(base, **overrides)


@dataclass
class AssScript:
    """一份完整的 ASS 内容。"""

    style: SubtitleStyle
    lines: list[SubtitleLine] = field(default_factory=list)
    canvas: tuple[int, int] = (1080, 1920)
    fps: float = 30.0

    def add(self, line: SubtitleLine) -> None:
        self.lines.append(line)
