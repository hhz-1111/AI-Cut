"""字幕样式模板：复刻剪映原片的那四项实测值。

**只覆盖这四项**（用户明确要求，字体动画先不做）：
    字号、位置、颜色、描边粗细

**为什么要有这个模板**：这四项的实测值原本散在 `style.py` 的默认值里，
既没法按工程覆盖，也没地方标注"这是从哪条片子量出来的"。
收成一份模板后：
  · 换片子只要换一份模板（`config/style.json`）
  · 每个值都能追到来源
  · UI 上的"样式"面板直接读写它

**所有数值都以基准画布 1080×1920 为准**，别的画布由 SubtitleStyle 等比缩放。
"""

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .fonts import DEFAULT_FONT
from .metrics import DEFAULT_WIDTH_SCALE, REFERENCE_HEIGHT
from .style import (
    DEFAULT_OUTLINE_COLOR,
    DEFAULT_PRIMARY_COLOR,
    SubtitleStyle,
)

#: 默认字体动画：不做。留着这个字段是为了让配置格式将来能扩展，
#: 现在只有 "none" 一个合法值（用户拍板：动画不模仿）。
ANIMATION_NONE = "none"

#: 量测用的原生画布。样式模板里的像素值都是在这个画布上量的。
#: 本项目的样片是 720p（720 宽 × **1280** 高）—— 别把高度填成 720。
NATIVE_CANVAS_WIDTH = 720
NATIVE_CANVAS_HEIGHT = 1280


@dataclass(frozen=True)
class StyleTemplate:
    """一份字幕样式。

    **数值都是在实测那条片子的原生画布上量到的**（本项目的样片是 720×1280），
    因为量测脚本读出来的就是这个口径。转成渲染样式时再换算到基准画布，
    这样配置文件里的数字跟"量出来的数"长得一样，好核对。
    """

    font: str = DEFAULT_FONT
    #: 剪映 UI 里那个字号（在原生画布上实测，比如 94）。
    #: 用剪映的字号而不是像素值，是为了跟用户对得上话。
    font_size: float = 94.0
    #: 文字中心坐标（原生画布实测：720p 下 (366, 901)）
    x: float = 366.0
    y: float = 901.0
    primary_color: str = DEFAULT_PRIMARY_COLOR
    outline_color: str = DEFAULT_OUTLINE_COLOR
    #: 描边粗细（原生画布实测：720p 下 5.5px）
    outline_width: float = 5.5
    #: 剪映对字的横向加宽（实测 1.08 倍）
    width_scale: float = DEFAULT_WIDTH_SCALE
    animation: str = ANIMATION_NONE

    def to_style(self) -> SubtitleStyle:
        """转成渲染用的 SubtitleStyle（数值换成基准画布 1920）。

        这一步漏了或方向搞反都会全错，所以有单测守着闭合性：
        模板里的字号换过去再渲出来，必须还是同一个字号。
        """
        factor = REFERENCE_HEIGHT / NATIVE_CANVAS_HEIGHT
        return SubtitleStyle(
            font=self.font,
            size=_ink_height_at_reference(self.font_size),
            x=self.x * factor,
            y=self.y * factor,
            primary_color=self.primary_color,
            outline_color=self.outline_color,
            outline_width=self.outline_width * factor,
            width_scale=self.width_scale,
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "StyleTemplate":
        known = {f for f in cls().__dict__}
        unknown = set(data) - known
        if unknown:
            raise ValueError(
                f"样式配置里有不认识的字段：{'、'.join(sorted(unknown))}。"
                f"目前支持的是：{'、'.join(sorted(known))}"
            )
        return replace(cls(), **{k: v for k, v in data.items() if k in known})


#: 实测标定：720p（720×1280）画布上，字号 94 得到墨迹高 56px。
#: 跟 metrics.py 的锚点**必须是同一个点、同一套量法**，别各写各的。
#: 换算系数：720p 上的字号 ↔ 基准画布（1920）上的墨迹高。
#:
#: ⚠️ 这个数**不能靠锚点现推**。`scaled_values` 里还有一层
#: `画布高/1920` 的缩放，两套换算叠起来极容易把方向搞反
#:（我在这里错过五次）。所以直接钉成实测值：
#:     基准画布墨迹高 84 → 720p 出 Fontsize 94
#: 有单测守着闭合性：模板写 94，渲到 720 必须还是 94。
_REFERENCE_INK_PER_POINT = 84.0 / 94.0


def _ink_height_at_reference(font_size: float) -> float:
    """原生画布（720×1280）上的字号 → 基准画布（1080×1920）上的墨迹高。"""
    return font_size * _REFERENCE_INK_PER_POINT


def load_template(path: Path | None) -> StyleTemplate:
    """从 JSON 读样式模板。没有文件就用默认值（那套实测值）。"""
    if path is None or not Path(path).is_file():
        return StyleTemplate()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"样式配置读不出来（{path}）：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"样式配置最外层要是一个对象，收到 {type(data).__name__}")
    return StyleTemplate.from_dict(data)
