"""字幕样式的「剪映参数」模型 —— 给前端读写用。

**为什么要这一层**：前端要让用户调字号/位置/颜色/描边这些值。
如果前端直接改渲染用的像素值，用户改一个数就会让整个换算链失控。
所以分成两层：

    剪映参数（这一层）        渲染参数（渲染器那一层）
    字号 13、描边 40、         ASS Fontsize、Outline、像素坐标
    颜色 #FFFFFF、位置 -0.4391
         │                        ▲
         └──── 换算（draft_units）─┘

前端只碰**剪映参数**（跟剪映面板一一对应，用户一看就懂），
换算由后端负责。这样：
  · 前端界面的数字 = 剪映里看到的数字，不会有"填 40 出来不是 40"的困惑
  · 换导出分辨率不用改配置，只改画布尺寸即可
  · 换算公式改了，配置不用动

**哪些值已验证、哪些还是标定值，见 draft_units.py 的说明。**
"""

from dataclasses import asdict, dataclass, replace

from .draft_sizing import border_outline_value, ink_height_of, letter_spacing_value
from .draft_units import Canvas, panel_x_of, panel_y_of, position_of
from .fonts import DEFAULT_FONT

#: 前端滑杆/输入框的取值范围（跟剪映面板一致）。
#: 前端拿这个渲染控件，后端拿它做校验，两边不会打架。
FONT_SIZE_RANGE = (1, 100)
BORDER_WIDTH_RANGE = (0, 100)
ALPHA_RANGE = (0, 100)


@dataclass(frozen=True)
class SubtitleStyleParams:
    """一份字幕样式的「剪映参数」。前端读写的就是这一份。

    字段名跟剪映面板对齐，数值也用剪映的口径（不是像素）。
    """

    #: 字体（给用户看的名字，如"特黑体"）
    font: str = DEFAULT_FONT
    #: 字号。剪映面板上那个数字（实测这支片子是 13）
    font_size: float = 13.0
    #: 文字颜色 #RRGGBB
    text_color: str = "#FFFFFF"
    #: 描边颜色与粗细。粗细是剪映面板上那个数字（实测统一是 40）
    border_color: str = "#000000"
    border_width: float = 40.0
    border_alpha: float = 100.0
    #: 位置。剪映面板上的 X / Y（实测 Y = -843 对应草稿 transform_y -0.4391）
    #: 这里存**草稿的归一化值**（-1~1），因为它是无歧义的；
    #: 面板那个 -843 的换算还没定下来（见 draft_units.py）。
    transform_x: float = 0.0
    transform_y: float = -0.4391
    #: 阴影（剪映的"发光"就是这个）
    shadow_distance: float = 0.0
    shadow_alpha: float = 0.0
    shadow_color: str = "#000000"
    #: 字间距 / 行间距（剪映面板上的值）
    letter_spacing: float = 1.0
    line_spacing: float = 4.0
    #: 剪映对文字额外做的缩放（草稿里的 clip.scale）。
    #: ⚠️ **它跟字号要合起来看**：视觉大小 ≈ 字号 × 缩放
    #: （实测 18×1.2 ≈ 21×1.0）。默认值 1.2 来自配对样本 (2)。
    clip_scale: float = 1.2

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "SubtitleStyleParams":
        known = set(cls().__dict__)
        unknown = set(data) - known
        if unknown:
            raise ValueError(
                f"样式参数里有不认识的字段：{'、'.join(sorted(unknown))}。"
                f"支持的是：{'、'.join(sorted(known))}"
            )
        return replace(cls(), **{k: v for k, v in data.items() if k in known})

    def validate(self) -> None:
        """前端提交上来的值要能挡住明显不合理的。消息给人看。"""
        low, high = FONT_SIZE_RANGE
        if not low <= self.font_size <= high:
            raise ValueError(f"字号要在 {low}~{high} 之间，收到 {self.font_size}")
        low, high = BORDER_WIDTH_RANGE
        if not low <= self.border_width <= high:
            raise ValueError(f"描边粗细要在 {low}~{high} 之间，收到 {self.border_width}")
        for name, value in (("文字颜色", self.text_color),
                            ("描边颜色", self.border_color)):
            _require_hex(value, name)
        # 位置范围 ±1 —— 实测 -0.5208 是合法的（对应面板 Y -1000）。
        # 我一度以为是 ±0.5（从"单位是半个画布高"推的），但用户把字幕
        # 往下挪到面板 -1000 就推翻了那个推断：文字块可以移出画面。
        if not -1.0 <= self.transform_x <= 1.0:
            raise ValueError(
                f"横向位置要在 -1~1 之间（对应面板 ±画布宽），"
                f"收到 {self.transform_x}")
        if not -1.0 <= self.transform_y <= 1.0:
            raise ValueError(
                f"纵向位置要在 -1~1 之间（对应面板 ±画布高，"
                f"1920 高就是 ±1920），收到 {self.transform_y}")

    def panel_position(self, canvas: Canvas) -> tuple[int, int]:
        """换算成剪映面板上显示的 X / Y 数字。

        **前端要用面板值编辑的话就用这个** —— 面板上的 Y 就是你截图里
        那个 -843，跟草稿的 transform_y 是同一个量（实测零误差）：

            面板 Y = transform_y × 导出高

        注意它**依赖导出高**：同一份样式换分辨率导出，面板数字会变，
        但归一化值不变。所以配置里存归一化值（无歧义），
        面板数字按当前画布现算。
        """
        return (panel_x_of(self.transform_x, canvas),
                panel_y_of(self.transform_y, canvas))

    def scaled_for(self, canvas: Canvas) -> dict:
        """换算成渲染要用的值。**换算只在这里发生。**

        ⚠️ 两个踩过的坑：

        1. 这里返回的**不是**剪映的字号，而是**导出画面上的墨迹高（像素）**。
           剪映那个 18 是它自己的刻度，不能直接当像素用。
        2. **字号要乘 `clip_scale`**。剪映的字号和缩放是两项，
           但视觉大小取决于两者相乘（用户实测：18×1.2 ≈ 21×1.0）。
           只用字号的话，三个样本怎么都对不齐。
        """
        effective = self.font_size * self.clip_scale
        x, y = position_of(self.transform_x, self.transform_y, canvas)
        return {
            "font": self.font,
            "effective_font_size": effective,
            "ink_height": ink_height_of(effective, canvas),
            "x": x,
            "y": y,
            "text_color": self.text_color,
            "border_color": self.border_color,
            # 描边也跟着有效字号走（实测描边 ≈ 有效字号 × 0.11 × 面板/40）
            "outline": border_outline_value(self.border_width, effective, canvas),
            "border_alpha": self.border_alpha,
            "shadow_distance": self.shadow_distance,
            "shadow_alpha": self.shadow_alpha,
            "shadow_color": self.shadow_color,
            # 字间距是标定值（见 draft_units.LETTER_SPACING_TO_ASS），不是推导公式。
            "letter_spacing": letter_spacing_value(self.letter_spacing, canvas),
            "line_spacing": self.line_spacing,
            "clip_scale": self.clip_scale,
        }


def _require_hex(value: str, label: str) -> None:
    text = str(value or "")
    if not (text.startswith("#") and len(text) == 7):
        raise ValueError(f"{label}要写成 #RRGGBB 的形式，收到 {value!r}")
    try:
        int(text[1:], 16)
    except ValueError as exc:
        raise ValueError(f"{label}里有不是十六进制的字符：{value!r}") from exc


def ui_border_of(border_width: float) -> float:
    """描边粗细 → 草稿里的归一化值（前端一般不用，但导出草稿要用）。"""
    return border_width / 100.0 * 0.2


__all__ = [
    "ALPHA_RANGE",
    "BORDER_WIDTH_RANGE",
    "FONT_SIZE_RANGE",
    "SubtitleStyleParams",
    "calibrated_canvas_height",
    "calibrated_ink_per_point",
    "panel_y_of",
    "ui_border_of",
    "ui_border_width",
]
