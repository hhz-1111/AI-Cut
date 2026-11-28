"""工程级字幕样式（归一化口径），以及它到渲染样式 SubtitleStyle 的映射。

**为什么要这一层**：以前的样式是全局的 `config/style.json`（StyleTemplate），
一个工程改样式会连累别的工程；而且它的数值口径是"720p 量测像素"，
前端做预览时得自己猜换算。这里改成**每个工程在时间轴里存一份**、数值全部归一化：

  · 字号 / 描边 / 阴影 / 字距都是**占画面高度的百分比**（与画布无关）
  · 位置是 **0~1 的相对坐标**（文字中心，0=左/上，1=右/下）
  · 颜色统一 `#RRGGBB`

这样前端预览和出片用同一份数字，换 720p / 1080p 画布都不用改。

字号/描边/水平位置对齐现有实测那套（见 `style.py` / `style_template.py`）：
    4.375% × 1920 = 84（墨迹高），0.4297% × 1920 ≈ 8.25（描边），
    0.5083 × 1080 ≈ 549。垂直位置 2026-11-26 按用户要求从 0.7039 上调到 0.66
    （1920 画布上文字中心 ≈1267），给左下角横幅角标让出空间。
老工程时间轴里没有 `subtitles.style` 时，渲染仍回退到全局 StyleTemplate，
老工程画面不因这次默认值调整而改变。
"""

from dataclasses import asdict, dataclass, fields, replace

from .fonts import DEFAULT_FONT
from .metrics import REFERENCE_HEIGHT, REFERENCE_WIDTH
from .style import RGB_PATTERN, SubtitleStyle

#: 数值字段的取值范围和报错话术。范围是用户能在面板上拖到的物理范围，
#: 不是内部实现的顺手值 —— 超出就明确说哪里不对。
_RANGES = {
    "size_pct": (0.5, 20.0, "字号占比要在 0.5–20 之间（占画面高度的百分比）"),
    "outline_pct": (0.0, 5.0, "描边占比要在 0–5 之间（占画面高度的百分比）"),
    "position_x": (0.0, 1.0, "水平位置要在 0–1 之间（0=左，1=右）"),
    "position_y": (0.0, 1.0, "垂直位置要在 0–1 之间（0=上，1=下）"),
    "line_spacing_pct": (-20.0, 50.0, "行距占比要在 -20–50 之间（占画面高度的百分比）"),
    "box_radius_pct": (
        0.0, 50.0, "底框圆角占比要在 0–50 之间（占字墨迹高度的百分比）"),
}

_COLOR_FIELDS = ("color", "outline_color", "box_color")
_BOOL_FIELDS = ("bold", "box_enabled")
@dataclass(frozen=True)
class SubtitleStyleSpec:
    """一份工程级字幕样式。所有数值都与画布无关（归一化）。"""

    font: str = DEFAULT_FONT
    #: 字号：汉字墨迹高度占画面高度的百分比（4.375 → 1920 高画布上 84px）
    size_pct: float = 4.375
    bold: bool = True
    color: str = "#FFFFFF"
    outline_color: str = "#000000"
    #: 描边宽度占画面高度的百分比（0.4297 → 1920 高画布上 ≈8.25px）
    outline_pct: float = 0.4297
    #: 阴影深度占画面高度的百分比。0 = 不描阴影
    shadow_pct: float = 0.0
    #: 文字中心相对坐标
    position_x: float = 0.5083
    position_y: float = 0.66
    #: 横向加宽倍数。字幕只等比例缩放，**不再做横向拉伸**（2026-11-04 定）。
    width_scale: float = 1.0
    #: 字距，占画面高度的百分比
    letter_spacing_pct: float = 0.0
    #: 行距，占画面高度的百分比（两行字幕之间额外加的距离）
    line_spacing_pct: float = 0.0
    box_enabled: bool = False
    box_color: str = "#000000"
    #: 底框透明度，跟 ASS 一致：0 = 不透明，255 = 全透明
    box_alpha: int = 128
    #: 底框圆角半径占**字墨迹高度**的百分比。0 = 直角，18 = 现有默认观感
    box_radius_pct: float = 18.0

    @classmethod
    def from_dict(cls, data: dict | None) -> "SubtitleStyleSpec":
        """从时间轴 JSON 读一份样式。未知字段/非法值都给中文报错，不静默忽略。"""
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError(f"字幕样式要是一个对象，收到 {type(data).__name__}")

        known = {item.name for item in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(
                f"字幕样式里有不认识的字段：{'、'.join(sorted(unknown))}。"
                f"支持的字段是：{'、'.join(sorted(known))}")
        checked = {key: _checked_value(key, value) for key, value in data.items()}
        return replace(cls(), **checked)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_style(self, canvas: tuple[int, int] | None = None) -> SubtitleStyle:
        """映射到渲染用的 `SubtitleStyle`。

        SubtitleStyle 的数值口径统一是基准画布 1080×1920，真正的画布缩放由它的
        `scaled_values(canvas)` 负责，所以这里按基准画布换算；`canvas` 只是让
        调用方把当前画布顺手传进来，函数本身不用它。
        """
        ink_height = self.size_pct / 100 * REFERENCE_HEIGHT
        return SubtitleStyle(
            font=self.font,
            size=ink_height,
            primary_color=self.color,
            outline_color=self.outline_color,
            outline_width=self.outline_pct / 100 * REFERENCE_HEIGHT,
            shadow_depth=self.shadow_pct / 100 * REFERENCE_HEIGHT,
            bold=self.bold,
            x=self.position_x * REFERENCE_WIDTH,
            y=self.position_y * REFERENCE_HEIGHT,
            letter_spacing=self.letter_spacing_pct / 100 * REFERENCE_HEIGHT,
            line_spacing=self.line_spacing_pct / 100 * REFERENCE_HEIGHT,
            width_scale=self.width_scale,
            opaque_box=self.box_enabled,
            box_color=self.box_color,
            box_alpha=self.box_alpha,
            box_radius=self.box_radius_pct / 100 * ink_height,
        )


def style_from_timeline(timeline) -> SubtitleStyleSpec:
    """时间轴里存的工程级样式；没有或者写坏了都给默认 spec。

    写坏了不能把出片搞挂（样式只是画面细节）。渲染路径会先严格解析一次，
    有问题时在 warnings 里说明"这次先用默认样式"。
    """
    raw = (timeline.subtitles or {}).get("style")
    if not raw:
        return SubtitleStyleSpec()
    try:
        return SubtitleStyleSpec.from_dict(raw)
    except ValueError:
        return SubtitleStyleSpec()


#: 量出来的水平位置离画布中心多近时按中心落（0.06 = 画布宽的 6%）。
#: 原片量测偶尔会把旁边的高亮/边框算进包围盒，导致中心偏右几%；短字幕又是
#: 居中排的，这种小偏差直接归中，避免预览/出片看起来"整排字幕往右歪"。
CENTER_TOLERANCE = 0.06


def centered_x(value: float) -> float:
    """水平位置离中心够近就按 0.5 落；明显偏左/偏右的保留原值。"""
    number = float(value)
    return 0.5 if abs(number - 0.5) <= CENTER_TOLERANCE else number


def style_for_render(timeline, canvas: tuple[int, int],
                     fallback: SubtitleStyle) -> tuple[SubtitleStyle, str]:
    """渲染用样式 + 提醒（空串表示一切正常）。

    工程存了 `subtitles.style` 就用它（预览/渲染同源）；没存就原样用 fallback ——
    那是全局 StyleTemplate，老工程默认画面一个字都不能变；存坏了就用默认 spec
    并在提醒里说清楚，出片不因为样式配置失败。
    量出来的样式（非手动）水平位置靠近中心时归中，见 `centered_x`。
    """
    raw = (timeline.subtitles or {}).get("style")
    if not raw:
        return fallback, ""
    try:
        spec = SubtitleStyleSpec.from_dict(raw)
        if not _manual_style(timeline):
            spec = replace(spec, position_x=centered_x(spec.position_x))
        return spec.to_style(canvas), ""
    except ValueError as exc:
        return (style_from_timeline(timeline).to_style(canvas),
                f"这个工程存的字幕样式看不懂（{exc}），这次先用默认样式出片")


def _manual_style(timeline) -> bool:
    """用户在字幕面板手动调过样式：位置以用户为准，不自动归中。"""
    source = (timeline.subtitles or {}).get("style_source")
    return isinstance(source, dict) and source.get("kind") == "manual"


def _checked_value(key: str, value):
    """把 JSON 里的一格值校验/归一化。"""
    if key in _COLOR_FIELDS:
        return _color(key, value)
    if key in _BOOL_FIELDS:
        return bool(value)
    if key == "font":
        return str(value).strip()
    if key == "box_alpha":
        return _alpha(value)
    number = _number(key, value)
    return _in_range(key, number) if key in _RANGES else number


def _number(key: str, value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"字幕样式的「{key}」要是一个数字，收到 {value!r}") from exc


def _in_range(key: str, value: float) -> float:
    low, high, message = _RANGES[key]
    if not low <= value <= high:
        raise ValueError(f"{message}，收到 {value}")
    return value


def _alpha(value) -> int:
    number = _number("box_alpha", value)
    if not float(number).is_integer():
        raise ValueError(f"底框透明度要是一个整数，收到 {value!r}")
    if not 0 <= number <= 255:
        raise ValueError(f"底框透明度要在 0–255 之间，收到 {int(number)}")
    return int(number)


def _color(key: str, value) -> str:
    """颜色统一成 `#RRGGBB`（大写）。写错就报清楚是哪个字段。"""
    text = str(value).strip()
    match = RGB_PATTERN.match(text)
    if not match:
        label = {"color": "文字颜色", "outline_color": "描边颜色",
                 "box_color": "底框颜色"}[key]
        raise ValueError(f"{label}要写成 #RRGGBB 的形式，收到 {value!r}")
    return f"#{match.group(1).upper()}"
