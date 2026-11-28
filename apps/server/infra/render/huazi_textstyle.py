"""按剪映 TextStyle（effectStyle.json）的参数画花字：多阴影 + 描边 + 填充 + 内阴影。

和着色器类（`huazi_sdf.py`）的区别：那个是按 SDF 阈值逐层铺，这个是"剪映多阴影"语义 ——
每个阴影都是一份字形（按角度位移、按羽化模糊），层的叠放顺序和列表相反（列表第一个在最上面）。

参数全部来自 `config/huazi_styles.json` 的 `textstyle` 段（原值直接搬自 effectStyle.json），
只有"参数单位 → 像素"的比例是标定的，见 workspace/reports/huazi/TEXTSTYLE_ACCEPTANCE.md。

角度约定（数据定过）：阴影位移是 y 轴朝上（dy = -sin），渐变角度是 y 轴朝下（+sin）。
"""

import cv2
import numpy as np

from . import huazi_sdf


def _alpha(field: np.ndarray, spread: float) -> np.ndarray:
    """距离场（内负外正）→ 覆盖度；spread 是往外扩的像素。"""
    return np.clip(0.5 + spread - field, 0.0, 1.0)


def _blur(alpha: np.ndarray, radius: float) -> np.ndarray:
    """羽化用方框模糊：参考帧的发光剖面是直线段，高斯会给出 erf 曲线，对不上。"""
    if radius < 0.5:
        return alpha
    size = int(round(radius)) * 2 + 1
    return cv2.boxFilter(alpha, -1, (size, size))


def _over(rgb, alpha_acc, layer, color):
    cover = layer[:, :, None]
    rgb = rgb * (1.0 - cover) + np.asarray(color, np.float32) * cover
    return rgb, alpha_acc + layer * (1.0 - alpha_acc)


def _gradient_rgb(shape: tuple, window: tuple, gradient: dict) -> np.ndarray:
    """按 angle（y 朝下，90 = 从上到下）在给定范围里插值三色渐变。"""
    stops = sorted(zip(gradient["percent"], gradient["color"]))
    ys, xs = np.mgrid[0:shape[0], 0:shape[1]].astype(np.float32)
    theta = np.deg2rad(gradient["angle"])
    cos, sin = np.cos(theta), np.sin(theta)
    x0, y0, x1, y1 = window
    corners = [x * cos + y * sin for x in (x0, x1) for y in (y0, y1)]
    low, high = min(corners), max(corners)
    t = np.clip((xs * cos + ys * sin - low) / max(high - low, 1e-6), 0.0, 1.0)
    out = np.empty((*shape, 3), np.float32)
    positions = [position for position, _ in stops]
    for channel in range(3):
        out[:, :, channel] = np.interp(t, positions,
                                       [color[channel] for _, color in stops])
    return out


def _content_rgb(content: dict, shape: tuple, window: tuple) -> np.ndarray:
    if content.get("render_type") == "gradient" and content.get("gradient"):
        return _gradient_rgb(shape, window, content["gradient"])
    solid = np.array(content["solid"], np.float32)
    rgb = np.empty((*shape, 3), np.float32)
    rgb[:] = solid
    return rgb


def _gradient_window(window: tuple, font_px: float, units: dict) -> tuple:
    """内阴影渐变铺在**文字行框**上，不是墨迹外框（文件里没有行框信息，只能标定）。"""
    x0, y0, x1, y1 = window
    center = (y0 + y1) / 2.0 + units["gradient_offset"] * font_px
    half = units["gradient_span"] * font_px / 2.0
    return x0, center - half, x1, center + half


def _window(alpha: np.ndarray) -> tuple:
    ys, xs = np.where(alpha > 0.5)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _shadow_layer(field: np.ndarray, shadow: dict, body_px: float,
                  font_px: float, units: dict) -> np.ndarray:
    distance = shadow["distance"] * font_px * units["distance_ratio"]
    theta = np.deg2rad(shadow["angle"])
    moved = huazi_sdf.shift(field, distance * np.cos(theta), -distance * np.sin(theta))
    layer = _alpha(moved, body_px)
    radius = shadow["feather"] * font_px * units["feather_ratio"]
    return _blur(layer, radius) * shadow["alpha"]


def _inner_layer(field: np.ndarray, inner: dict, font_px: float, units: dict) -> np.ndarray:
    """内阴影：字形和位移后的字形取交集，交集外的那条窄边就是亮边。"""
    distance = inner["distance"] * font_px * units["distance_ratio"]
    theta = np.deg2rad(inner["angle"])
    moved = huazi_sdf.shift(field, distance * np.cos(theta), -distance * np.sin(theta))
    region = _alpha(field, 0.0) * _alpha(moved, 0.0)
    radius = inner["feather"] * font_px * units["feather_ratio"]
    return _blur(region, radius) * inner["alpha"]


def _paste(target: np.ndarray, source: np.ndarray, left: int, top: int) -> None:
    height, width = source.shape[:2]
    src_left, src_top = max(-left, 0), max(-top, 0)
    dst_left, dst_top = max(left, 0), max(top, 0)
    rows = min(height - src_top, target.shape[0] - dst_top)
    cols = min(width - src_left, target.shape[1] - dst_left)
    if rows > 0 and cols > 0:
        target[dst_top:dst_top + rows, dst_left:dst_left + cols] = \
            source[src_top:src_top + rows, src_left:src_left + cols]


def render(master: np.ndarray, style: dict, ink_height: float,
           center: tuple[int, int], canvas: tuple[int, int],
           line_window: tuple | None = None,
           origin: tuple[int, int] = (0, 0),
           font_px: float | None = None) -> np.ndarray:
    """text + 样式 → 整画布 RGBA（0~1，直通 alpha）。`style` 是 config 里的 textstyle 段。

    `line_window` / `origin` 给逐字栅格用：每个字单独画时，渐变要按**整行**的字框算
    （不然每个字各来一遍渐变，拼回去和整行渲染对不上）。
    `font_px` 给定时直接用整行字号（逐字栅格必须传，见 `huazi_sdf.render` 同名参数）。
    """
    units = style["units"]
    font_px = _font_of(master, ink_height) if font_px is None else font_px
    field = huazi_sdf.shift(huazi_sdf.distance_at(master, font_px), *units["shift_px"])
    body_px = style["strokes"][0]["width"] * font_px * units["stroke_ratio"]
    glyph, body = _alpha(field, 0.0), _alpha(field, body_px)
    window = _window(glyph)
    base_window = window if line_window is None else (
        line_window[0] - origin[0], line_window[1] - origin[1],
        line_window[2] - origin[0], line_window[3] - origin[1])
    gradient_window = _gradient_window(base_window, font_px, units)

    rgb = np.zeros((*glyph.shape, 3), np.float32)
    alpha_acc = np.zeros(glyph.shape, np.float32)
    for shadow in reversed(style["shadows"]):
        layer = _shadow_layer(field, shadow, body_px, font_px, units)
        rgb, alpha_acc = _over(rgb, alpha_acc, layer, shadow["content"]["solid"])
    rgb, alpha_acc = _over(rgb, alpha_acc, body, style["strokes"][0]["content"]["solid"])
    fill = _content_rgb(style["fill"], glyph.shape, gradient_window)
    rgb, alpha_acc = _over(rgb, alpha_acc, glyph, fill)
    for inner in style["inner_shadows"]:
        layer = _inner_layer(field, inner, font_px, units)
        color = _content_rgb(inner["content"], glyph.shape, gradient_window)
        rgb, alpha_acc = _over(rgb, alpha_acc, layer, color)

    out = np.zeros((canvas[1], canvas[0], 4), np.float32)
    ink_cx, ink_cy = (window[0] + window[2]) / 2.0, (window[1] + window[3]) / 2.0
    straight = huazi_sdf.to_straight(np.dstack([np.clip(rgb, 0, 1),
                                                np.clip(alpha_acc, 0, 1)]))
    _paste(out, straight, int(round(center[0] - ink_cx)), int(round(center[1] - ink_cy)))
    return out


def _font_of(master: np.ndarray, ink_height: float) -> float:
    """字号：跟着色器类共用同一套"字墨迹高 → 字号"换算，保证两种花字一样大。"""
    return huazi_sdf.font_for_ink(master, ink_height)[0]
