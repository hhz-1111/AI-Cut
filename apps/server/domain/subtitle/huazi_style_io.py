"""读花字样式表 + 逐字段中文报错。

规则和动画预设表一致：
  · 文件不存在 = 空表（花字功能不启用，出片不能因为少个配置文件就挂）；
  · 文件写坏了 = 抛 ValueError，消息要说清楚"第几个样式、哪个字段"。
"""

import json
import re
from pathlib import Path

from .huazi_style import (
    KINDS,
    SDF_KIND,
    TEXTSTYLE_KIND,
    HuaziCatalog,
    HuaziGradient,
    HuaziLayer,
    HuaziOutline,
    HuaziStyle,
)

COLOR_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")
DEFAULT_FONT = "特黑体"
#: 纯参数类花字必须给的换算比例（缺了画不出来，提前报清楚）
TEXTSTYLE_UNITS = ("stroke_ratio", "distance_ratio", "feather_ratio",
                   "shift_px", "gradient_span", "gradient_offset")


def load_huazi_catalog(path) -> HuaziCatalog:
    """读样式表。路径为空 / 文件不存在都返回空表；写坏了才抛错。"""
    if not path:
        return HuaziCatalog()
    target = Path(path)
    if not target.is_file():
        return HuaziCatalog()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"花字样式表读不出来（{target}）：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"花字样式表最外层要是一个对象（{target}）")
    raw_styles = data.get("styles")
    if not isinstance(raw_styles, list):
        raise ValueError(f"花字样式表里的 styles 要是一个数组（{target}）")
    styles = tuple(_style_of(raw, index) for index, raw in enumerate(raw_styles))
    _check_unique(styles)
    return HuaziCatalog(styles=styles)


def _style_of(raw, index: int) -> HuaziStyle:
    where = f"第 {index + 1} 个花字样式"
    if not isinstance(raw, dict):
        raise ValueError(f"{where}要是一个对象，收到 {type(raw).__name__}")
    style_id = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not style_id or not name:
        raise ValueError(f"{where}缺 id 或 name（两个都要写）")
    kind = str(raw.get("kind") or SDF_KIND).strip()
    if kind not in KINDS:
        raise ValueError(f"「{name}」的 kind 只能写 {'/'.join(KINDS)}，收到 {kind!r}")
    font = str(raw.get("font") or DEFAULT_FONT).strip()
    if kind == SDF_KIND:
        return _sdf_style(raw, style_id, name, font, where)
    return _textstyle_of(raw, style_id, name, font, where)


def _textstyle_of(raw, style_id: str, name: str, font: str, where: str) -> HuaziStyle:
    """纯参数类（黄底）：只校验"画得出来"的必备结构，具体参数原样透传给栅格器。"""
    params = raw.get("textstyle")
    if not isinstance(params, dict):
        raise ValueError(f"{where}「{name}」的 textstyle 要是一个对象")
    units = params.get("units")
    if not isinstance(units, dict):
        raise ValueError(f"「{name}」的 textstyle.units 要是一个对象（单位换算比例）")
    missing = [key for key in TEXTSTYLE_UNITS if key not in units]
    if missing:
        raise ValueError(f"「{name}」的 textstyle.units 缺换算比例：{'、'.join(missing)}")
    if not isinstance(params.get("fill"), dict):
        raise ValueError(f"「{name}」的 textstyle.fill 要是一个对象")
    strokes = params.get("strokes")
    if not isinstance(strokes, list) or not strokes:
        raise ValueError(f"「{name}」的 textstyle.strokes 要是一个非空数组（至少一条描边）")
    for key in ("shadows", "inner_shadows"):
        if not isinstance(params.get(key), list):
            raise ValueError(f"「{name}」的 textstyle.{key} 要是一个数组")
    return HuaziStyle(id=style_id, name=name, kind=TEXTSTYLE_KIND, font=font, params=params)


def _sdf_style(raw, style_id: str, name: str, font: str, where: str) -> HuaziStyle:
    sdf = raw.get("sdf")
    if not isinstance(sdf, dict):
        raise ValueError(f"{where}「{name}」的 sdf 要是一个对象")
    layers = _layers_of(sdf.get("layers"), name)
    return HuaziStyle(
        id=style_id, name=name, kind=SDF_KIND, font=font, layers=layers,
        unit_ratio=_positive_of(sdf.get("unit_ratio"), 1.0, f"「{name}」的 unit_ratio"),
        offset_ratio=_positive_of(sdf.get("offset_ratio"), 1.0, f"「{name}」的 offset_ratio"),
        gradient_span=_positive_of(sdf.get("gradient_span"), 1.0,
                                   f"「{name}」的 gradient_span", allow_zero=True),
        gradient_offset=_number_of(sdf.get("gradient_offset"), 0.0,
                                   f"「{name}」的 gradient_offset"),
        texture_offsets=_offsets_of(sdf.get("texture_offsets"), f"「{name}」的 texture_offsets"),
    )


def _layers_of(raw, name: str) -> tuple[HuaziLayer, ...]:
    """层按"从后往前画"排列：数组第一个画在最底下。"""
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"「{name}」的 sdf.layers 要是一个非空数组（至少一层）")
    layers = []
    for index, item in enumerate(raw):
        where = f"「{name}」的第 {index + 1} 层"
        if not isinstance(item, dict):
            raise ValueError(f"{where}要是一个对象")
        layers.append(_layer_of(item, where))
    return tuple(layers)


def _layer_of(item: dict, where: str) -> HuaziLayer:
    return HuaziLayer(
        scale=_number_of(item.get("scale"), 0.0, f"{where}的 scale"),
        offset=_offset_of(item.get("offset"), where),
        color=_color_of(item.get("color"), f"{where}的 color"),
        outline_scale=_number_of(item.get("outline_scale"), 0.0,
                                 f"{where}的 outline_scale"),
        outline_color=_color_of(item.get("outline_color", "#000000"),
                                f"{where}的 outline_color"),
        blur_ratio=_positive_of(item.get("blur_ratio"), 0.0,
                                f"{where}的 blur_ratio", allow_zero=True),
        gradient=_gradient_of(item.get("gradient"), f"{where}的 gradient"),
        outlines=_outlines_of(item.get("outlines"), f"{where}的 outlines"),
        smoothing=_number_of(item.get("smoothing"), 0.0, f"{where}的 smoothing"),
        inner_shadow=bool(item.get("inner_shadow")),
        texture_level=int(_number_of(item.get("texture_level"), 0,
                                     f"{where}的 texture_level")),
        texture=_text_of(item.get("texture")),
        has_fill=bool(item.get("fill", True)),
        texture_scale=_positive_of(item.get("texture_scale"), 1.0,
                                   f"{where}的 texture_scale"),
        texture_rotate=_number_of(item.get("texture_rotate"), 0.0,
                                  f"{where}的 texture_rotate"),
        texture_strength=_number_of(item.get("texture_strength"), 1.0,
                                    f"{where}的 texture_strength"),
    )


def _gradient_of(raw, where: str) -> HuaziGradient | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{where} 要是一个对象（colors/percents/angle）")
    colors = raw.get("colors")
    percents = raw.get("percents")
    if not isinstance(colors, list) or not colors:
        raise ValueError(f"{where} 的 colors 要是一个非空数组")
    if not isinstance(percents, list) or len(percents) != len(colors):
        raise ValueError(f"{where} 的 percents 要和 colors 一样长")
    controls = raw.get("controls") or []
    if not isinstance(controls, list):
        raise ValueError(f"{where} 的 controls 要是一个数组")
    return HuaziGradient(
        colors=tuple(_color_of(color, f"{where} 的颜色") for color in colors),
        percents=tuple(float(value) for value in percents),
        controls=tuple(float(value) for value in controls),
        angle=_number_of(raw.get("angle"), 0.0, f"{where} 的 angle"),
    )


def _outlines_of(raw, where: str) -> tuple[HuaziOutline, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > 3:
        raise ValueError(f"{where} 要是一个 1~3 项的数组")
    outlines = []
    for index, item in enumerate(raw):
        label = f"{where} 的第 {index + 1} 条"
        if not isinstance(item, dict):
            raise ValueError(f"{label}要是一个对象")
        gradient = _gradient_of(item.get("gradient"), f"{label}的 gradient")
        if gradient is None:
            raise ValueError(f"{label}缺 gradient（描边颜色写在这里）")
        outlines.append(HuaziOutline(
            scale=_number_of(item.get("scale"), 0.0, f"{label}的 scale"),
            gradient=gradient))
    return tuple(outlines)


def _text_of(value) -> str | None:
    text = str(value or "").strip()
    return text or None


def _offsets_of(raw, label: str) -> tuple[tuple[float, float], ...]:
    """贴图每字偏移：[[u, v], ...]，按字序循环用。"""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ValueError(f"{label} 要是一个数组，元素是 [u, v]")
    offsets = []
    for index, item in enumerate(raw):
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError(f"{label} 第 {index + 1} 项要写成 [u, v] 两个数字")
        offsets.append((float(item[0]), float(item[1])))
    return tuple(offsets)


def _offset_of(raw, where: str) -> tuple[float, float]:
    if raw is None:
        return (0.0, 0.0)
    if not isinstance(raw, list) or len(raw) != 2:
        raise ValueError(f"{where}的 offset 要写成 [x, y] 两个数字")
    return (float(raw[0]), float(raw[1]))


def _number_of(value, fallback: float, label: str) -> float:
    if value is None:
        return fallback
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} 要是一个数字，收到 {value!r}")
    return float(value)


def _positive_of(value, fallback: float, label: str, allow_zero: bool = False) -> float:
    number = _number_of(value, fallback, label)
    if number < 0 or (number == 0 and not allow_zero):
        raise ValueError(f"{label} 要大于 0，收到 {number}")
    return number


def _color_of(value, label: str) -> str:
    text = str(value or "").strip()
    if not COLOR_PATTERN.match(text):
        raise ValueError(f"{label} 要写成 #RRGGBB，收到 {value!r}")
    return text.upper()


def _check_unique(styles: tuple[HuaziStyle, ...]) -> None:
    seen = set()
    for style in styles:
        if style.id in seen:
            raise ValueError(f"花字样式 id 重复了：{style.id}")
        seen.add(style.id)
