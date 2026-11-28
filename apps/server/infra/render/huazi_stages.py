"""着色器类花字的逐层合成：渐变 / 多层描边 / 贴图 / 内阴影 / 模糊。

按 `effect.frag` 的结构还原（每一层是一个 sprite）：
  · 段 = 主色 + 最多三条描边，从内往外；
  · 每段的 alpha = `linearstep(1-scale-sm, 1-scale+sm, distance)`；
  · 颜色级联 `FragColor = mix(cc, FragColor, 上一段 alpha)` —— 所以描边只留在外圈；
  · `TEXTURE_LEVEL` 是给某一段"贴上去"的门槛（主色 1、描边 1/2/3 对应 2/3/4）；
  · `INNERSHADOW` 把这一层的 alpha 再乘一刀（采样位移后的距离场）。

已知近似（验收文档里也写了）：贴图按整行归一化坐标采样，引擎是按每个字的局部 UV；
内阴影的位移量用图层 offset 近似；`_AngleVec` 用 (cosθ, sinθ) 近似。
"""

from pathlib import Path

import cv2
import numpy as np

from . import huazi_sdf

#: 贴图按直通 alpha 合成（透明区里的 RGB 是噪声，不能直接混）
_TEXTURES: dict[Path, np.ndarray | None] = {}
_MISSING = object()


def texture_of(path: Path | None) -> np.ndarray | None:
    """读贴图（直通 RGBA，0~1），按文件缓存；读不到返回 None（这一层就当没贴图）。"""
    if path is None:
        return None
    cached = _TEXTURES.get(path, _MISSING)
    if cached is not _MISSING:
        return cached
    buffer = np.fromfile(str(path), dtype=np.uint8) if Path(path).is_file() else None
    image = None if buffer is None else cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)
    if image is not None:
        image = image.astype(np.float32) / 255.0
        if image.ndim == 3 and image.shape[2] == 3:
            image = np.dstack([image, np.ones_like(image[:, :, :1])])
        image = image[:, :, [2, 1, 0, 3]]
    _TEXTURES[path] = image
    return image


def gradient_rgb(gradient, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """一条渐变在归一化坐标上的颜色。numpy 版，返回 H×W×3。

    v 要取负：引擎的贴图/字形 UV 是**Y 轴朝上**，我们图里的 v 是朝下的，
    不翻符号渐变方向会上下颠倒（拿封面标出来的）。
    """
    theta = np.deg2rad(gradient.angle)
    position = ((u - 0.5) * np.cos(theta) - (v - 0.5) * np.sin(theta) + 0.5)
    colors = [huazi_sdf._rgb(color) for color in gradient.colors]
    stops = list(gradient.percents)
    if len(colors) == 1:
        return np.broadcast_to(colors[0], (*u.shape, 3)).copy()
    if len(colors) == 2:
        stops = [stops[0], stops[1]]
        controls = [gradient.controls[0] if gradient.controls else (stops[0] + stops[1]) / 2]
        return _ramp(position, colors[0], colors[1], stops[0], controls[0])
    # 三段：引擎还有两个中间色槽，prefab 没存 → 用相邻两色中点近似
    mid_a = (colors[0] + colors[1]) / 2
    mid_b = (colors[1] + colors[2]) / 2
    controls = list(gradient.controls) or [(stops[0] + stops[1]) / 2, (stops[1] + stops[2]) / 2]
    left = _ramp(position, colors[0], mid_a, stops[0], controls[0])
    right = _ramp(position, mid_a, mid_b, controls[0], stops[1])
    far = _ramp(position, mid_b, colors[2], controls[1], stops[2])
    image = np.where((position >= controls[0])[:, :, None], right, left)
    return np.where((position >= controls[1])[:, :, None], far, image)


def _ramp(position: np.ndarray, left: np.ndarray, right: np.ndarray,
          low: float, high: float) -> np.ndarray:
    t = np.clip((position - low) / max(high - low, 1e-6), 0.0, 1.0)
    return left[None, None, :] * (1 - t[:, :, None]) + right[None, None, :] * t[:, :, None]


def _stages_of(layer) -> list[dict]:
    """一层里的段：主色 + 描边（给了 outlines 就用它，否则退化成一个旧式描边环）。"""
    stages = []
    if layer.has_fill:
        stages.append({"scale": layer.scale,
                       "gradient": layer.gradient or _solid_gradient(layer.color), "need": 1})
    if layer.outlines:
        for index, outline in enumerate(layer.outlines, start=1):
            stages.append({"scale": outline.scale, "gradient": outline.gradient,
                           "need": index + 1})
        return stages
    if layer.outline_scale > 0 or not stages:
        stages.append({"scale": layer.outline_scale,
                       "gradient": _solid_gradient(layer.outline_color), "need": 2})
    return stages


def _solid_gradient(color: str):
    from ...domain.subtitle.huazi_style import HuaziGradient

    return HuaziGradient(colors=(color,), percents=(0.0,))


def glyph_index_map(shape: tuple[int, int],
                    boxes: list[tuple[int, int, int, int]]) -> np.ndarray:
    """每个像素属于第几个字（-1 = 字外）。贴图按字偏移要用它。"""
    index = np.full(shape, -1, np.int16)
    for order, (left, top, right, bottom) in enumerate(boxes):
        index[top:bottom, left:right] = order
    return index


def _texture_at(image: np.ndarray, uv: tuple[np.ndarray, np.ndarray],
                layer, index_map: np.ndarray | None = None,
                offsets: tuple[tuple[float, float], ...] = ()) -> np.ndarray:
    """按归一化坐标采样贴图。

    贴图用**整行**坐标（参考帧的裂纹/光泽是横跨整行的长纹），再按字加偏移：
    引擎每个字的 uv 有随机偏移（texcoord3/4），这里用按参考帧标定的一组常量近似。
    """
    u, v = uv
    u = (u - 0.5) * layer.texture_scale + 0.5
    v = (v - 0.5) * layer.texture_scale + 0.5
    if offsets and index_map is not None:
        shifted_u = u.copy()
        shifted_v = v.copy()
        for order, (offset_u, offset_v) in enumerate(offsets):
            selected = index_map == order
            shifted_u[selected] = u[selected] + offset_u
            shifted_v[selected] = v[selected] + offset_v
        u, v = shifted_u, shifted_v
    if layer.texture_rotate:
        theta = np.deg2rad(layer.texture_rotate)
        base_u, base_v = u - 0.5, v - 0.5
        u = base_u * np.cos(theta) - base_v * np.sin(theta) + 0.5
        v = base_u * np.sin(theta) + base_v * np.cos(theta) + 0.5
    height, width = image.shape[:2]
    xs = np.clip(((u % 1.0) * (width - 1)).astype(np.int32), 0, width - 1)
    ys = np.clip(((v % 1.0) * (height - 1)).astype(np.int32), 0, height - 1)
    return image[ys, xs]


def _layer_target(field: np.ndarray, layer, sdf_px: float, font_px: float,
                  texture_root: Path | None, uv: tuple[np.ndarray, np.ndarray],
                  texture_uv: tuple[np.ndarray, np.ndarray] | None = None,
                  index_map: np.ndarray | None = None,
                  texture_offsets: tuple[tuple[float, float], ...] = ()):
    distance = 1.0 - field / sdf_px
    smoothing = 0.6 / max(sdf_px, 1.0) + layer.smoothing
    image = texture_of(texture_root / layer.texture
                       if texture_root and layer.texture else None)
    sampled = (_texture_at(image, texture_uv or uv, layer, index_map, texture_offsets)
               if image is not None else None)
    fragment = np.ones((*field.shape, 3), np.float32)
    previous = np.zeros(field.shape, np.float32)
    for stage in _stages_of(layer):
        cover = huazi_sdf.coverage(distance, stage["scale"], smoothing)
        color = gradient_rgb(stage["gradient"], *uv)
        if sampled is not None and layer.texture_level >= stage["need"]:
            alpha = sampled[:, :, 3:4] * layer.texture_strength
            color = color * (1 - alpha) + sampled[:, :, :3] * alpha
        fragment = color * (1 - previous[:, :, None]) + fragment * previous[:, :, None]
        previous = cover
    alpha = previous
    if layer.inner_shadow:
        alpha = alpha * _inner_cut(field, layer, sdf_px, smoothing, font_px)
    return _blurred(fragment, alpha, layer.blur_ratio * font_px)


def _inner_cut(field: np.ndarray, layer, sdf_px: float, smoothing: float,
               font_px: float) -> np.ndarray:
    """内阴影：用位移后的距离场再切一刀，让上层在某个方向"缺角"，露出底下的层。"""
    moved = huazi_sdf.shift(field, layer.offset[0] * font_px, -layer.offset[1] * font_px)
    cut = huazi_sdf.coverage(1.0 - moved / sdf_px, layer.scale, smoothing)
    return cut


def _blurred(fragment: np.ndarray, alpha: np.ndarray,
             sigma: float) -> tuple[np.ndarray, np.ndarray]:
    if sigma <= 0.05:
        return fragment * alpha[:, :, None], alpha
    blurred_alpha = cv2.GaussianBlur(alpha, (0, 0), sigma)
    blurred_rgb = cv2.GaussianBlur(fragment, (0, 0), sigma)
    return blurred_rgb * blurred_alpha[:, :, None], blurred_alpha


def glyph_boxes(field: np.ndarray) -> list[tuple[int, int, int, int]]:
    """把一行字按"字形框"切开：返回每个字的墨迹框（左, 上, 右, 下）。

    引擎的渐变/贴图是按**每个字**的四边形归一化的（`grad_u/v`、`uv4` 都来自字的 quad），
    按整行算会把渐变拉成一整条；汉字之间通常有空白列，用列投影切开就够用。
    """
    ink = (field < 0).astype(np.uint8)
    if not ink.any():
        return []
    columns = ink.sum(axis=0) > 0
    boxes, start = [], None
    for index, filled in enumerate(columns):
        if filled and start is None:
            start = index
        elif not filled and start is not None:
            boxes.append((start, index))
            start = None
    if start is not None:
        boxes.append((start, len(columns)))
    result = []
    for left, right in boxes:
        rows = np.where(ink[:, left:right].sum(axis=1) > 0)[0]
        if len(rows):
            result.append((left, int(rows.min()), right, int(rows.max()) + 1))
    return result


def glyph_uv(shape: tuple[int, int], boxes: list[tuple[int, int, int, int]],
             span: float = 1.0, offset: float = 0.0):
    """渐变的逐字归一化坐标；字框外用整行坐标兜底。

    引擎的字形四边形比墨迹高、上留白更多，所以墨迹在框里占的区间是
    `[offset, offset+span]`（拿参考帧的颜色-高度曲线拟合出来的，别再当 0~1 用）。
    """
    rows, cols = shape
    ys, xs = np.mgrid[0:rows, 0:cols].astype(np.float32)
    u = xs / max(cols - 1, 1)
    v = ys / max(rows - 1, 1)
    for left, top, right, bottom in boxes:
        width = max(right - left, 1)
        height = max(bottom - top, 1)
        u[top:bottom, left:right] = (xs[top:bottom, left:right] - left) / width
        v[top:bottom, left:right] = (
            offset + span * (ys[top:bottom, left:right] - top) / height)
    return u, v


def compose_layers(field: np.ndarray, style, font_px: float,
                   texture_root: Path | None = None,
                   uv_grad: tuple[np.ndarray, np.ndarray] | None = None,
                   uv_tex: tuple[np.ndarray, np.ndarray] | None = None,
                   texture_offsets: tuple[tuple[float, float], ...] | None = None):
    """每层单独算（返回 [(预乘 RGB, 覆盖率), ...]，数组第一个在最底下）。

    逐字动画要**按层**合成：整行渲染是"先铺所有字的黑阴影、再铺所有字的填充"，
    逐字分开画时如果按字顺序叠，后一个字的阴影会盖住前一个字的填充——看着像挤在一起。
    """
    sdf_px = style.unit_ratio * font_px
    boxes = glyph_boxes(field)
    grad_uv = uv_grad if uv_grad is not None else (
        glyph_uv(field.shape, boxes, style.gradient_span, style.gradient_offset)
        if boxes else huazi_sdf.line_uv(field))
    texture_uv = uv_tex if uv_tex is not None else huazi_sdf.line_uv(field)
    index_map = glyph_index_map(field.shape, boxes) if boxes else None
    if texture_offsets is None:
        texture_offsets = getattr(style, "texture_offsets", ())
    layers = []
    for layer in style.layers:
        moved = field
        # 带内阴影的层：offset 是内阴影采样偏移（frag 里 `_ShadowScale`），不挪字形本体。
        # 蓝底那几层没有内阴影，所以这个区别以前没暴露出来。
        if (layer.offset[0] or layer.offset[1]) and not layer.inner_shadow:
            moved = huazi_sdf.shift(field, layer.offset[0] * style.offset_ratio * font_px,
                                    -layer.offset[1] * style.offset_ratio * font_px)
        layers.append(_layer_target(moved, layer, sdf_px, font_px, texture_root,
                                    grad_uv, texture_uv, index_map, texture_offsets))
    return layers


def compose(field: np.ndarray, style, font_px: float,
            texture_root: Path | None = None,
            uv_grad: tuple[np.ndarray, np.ndarray] | None = None,
            uv_tex: tuple[np.ndarray, np.ndarray] | None = None,
            texture_offsets: tuple[tuple[float, float], ...] | None = None):
    """按配置顺序铺（数组第一个在最底下），返回预乘 RGBA。

    渐变用**逐字**坐标（引擎按字形四边形算），贴图用**整行**坐标
    （参考帧的裂纹/光泽是整行长纹，逐字采样会变成重复的小块）。

    `uv_grad` / `uv_tex` 是给"逐字栅格"用的：每个字单独画在一张小画布上时，
    坐标要按它在**整行里的位置**算，否则渐变和裂纹的位置会和整行渲染对不上。
    """
    canvas = np.zeros((*field.shape, 3), np.float32)
    alpha = np.zeros(field.shape, np.float32)
    for premult, cover in compose_layers(field, style, font_px, texture_root,
                                         uv_grad, uv_tex, texture_offsets):
        canvas = premult + canvas * (1 - cover[:, :, None])
        alpha = cover + alpha * (1 - cover)
    return np.dstack([canvas, alpha])
