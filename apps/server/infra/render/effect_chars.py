"""整行特效的「文字层」：普通字幕（libass 逐字栅格）/ 花字（逐字图）。

两种来源统一成一张整画布 RGBA，后面特效就只管材质，不管文字怎么来的：
  · 金粉：整行图（金粉不动文字，直接拿整行；花字就是花字 PNG）；
  · 冰雪：逐字变换（alpha / 绕 Y 轴横向压缩 / 整行 x 位移），逐字图来源二选一。

冰雪的逐字规则来自 `TextAnim.lua`（见 `docs/ANIM_SNOW_PACK.md` §3/§4）：
  lp_i   = remap01(start_i, start_i+窗口, cp)，start_i = 0.7059×(i-1)/(n-1)
  alpha_i= clamp01(lp_i / (曲线(lp_i)/100))
  旋转_i = -45°×(1-i/n)×(1-lp_i)（绕 Y 轴投影 = 横向乘 cos）
  dx     = 0.1×行宽×(1-cp)（整行一起，从右滑回原位）
"""

import math
from pathlib import Path

import cv2
import numpy as np

from . import effect_text


class EffectTextLayers:
    """按行产出"文字层"整画布 RGBA；普通行和花字行走同一套动画规则。"""

    def __init__(self, renderer: effect_text.EffectTextRenderer,
                 huazi_factory=None) -> None:
        self.renderer = renderer
        self.huazi_factory = huazi_factory
        self._huazi_chars = None

    def gold_text(self, spec) -> np.ndarray | None:
        """金粉的文字层：整行图（花字直接取花字 PNG）。"""
        if spec.huazi is not None:
            return self._huazi_line(spec)
        return self.renderer.whole_line(spec.text, spec.style,
                                        (spec.canvas_w, spec.canvas_h),
                                        highlight=getattr(spec, "highlight", ()))

    def snow_text(self, spec, params: dict, progress: float) -> np.ndarray | None:
        """冰雪的文字层：逐字变换后拼成整行图。"""
        motions = snow_motions(params, spec.text, progress)
        if spec.huazi is not None:
            return self._huazi_snow(spec, motions)
        return self._plain_snow(spec, motions)

    def snow_rest_box(self, spec, params: dict):
        """整行框：所有字都已在位（alpha=1、回正、无位移）时的墨迹框。

        剪映的雪花 quad 和辉光范围按整行所有字算（`cur_rect`），不随逐字淡入缩小；
        拿逐帧墨迹框当特效框会让雪花和辉光在前几帧缩成一团。
        """
        rest = self.snow_text(spec, params, 1.0)
        return None if rest is None else _alpha_box(rest)

    # ---------- 普通字幕（libass 逐字） ----------

    def _plain_snow(self, spec, motions) -> np.ndarray | None:
        chars = self.renderer.per_char(spec.text, spec.style,
                                        (spec.canvas_w, spec.canvas_h),
                                        highlight=getattr(spec, "highlight", ()))
        if chars is None:
            return None
        canvas = np.zeros((spec.canvas_h, spec.canvas_w, 4), np.float32)
        for image, motion in zip(chars, motions):
            box = _alpha_box(image)
            if box is None:
                continue
            _blend(canvas, _transform(image, box, motion), box, motion)
        return canvas

    # ---------- 花字（逐字图按层拼） ----------

    def _huazi_line(self, spec) -> np.ndarray | None:
        if self.huazi_factory is None:
            return None
        path = self.huazi_factory(spec.huazi)
        return None if path is None else _read_rgba(path)

    def _huazi_snow(self, spec, motions) -> np.ndarray | None:
        chars = self._huazi_char_factory()
        if chars is None:
            return None
        sprites = chars.sprites(spec.huazi)
        if not sprites:
            return None
        canvas = np.zeros((spec.canvas_h, spec.canvas_w, 4), np.float32)
        layer_count = max(len(sprite.layers) for sprite in sprites if sprite is not None)
        for layer in range(layer_count):
            for sprite, motion in zip(sprites, motions):
                if sprite is None:
                    continue
                source = sprite.layers[min(layer, len(sprite.layers) - 1)]
                image = _read_rgba(source)
                if image is None:
                    continue
                layers = image  # 逐字图本来就是裁好的小图，不用再按画布框裁
                local = (0, 0, layers.shape[1], layers.shape[0])
                center_x = sprite.rect[0] + sprite.rect[2] / 2.0 + motion["dx"]
                center_y = sprite.rect[1] + sprite.rect[3] / 2.0
                _paste(canvas, _transform(layers, local, motion), center_x, center_y)
        return canvas

    def _huazi_char_factory(self):
        if self.huazi_factory is None:
            return None
        if self._huazi_chars is None:
            from .huazi_chars import HuaziCharFactory

            self._huazi_chars = HuaziCharFactory(self.huazi_factory)
        return self._huazi_chars


def snow_motions(params: dict, text: str, progress: float) -> list[dict]:
    """每个字的 (alpha, 横向缩放, 水平位移)。`progress` 是整行动画进度。"""
    letters = params["letters"]
    count = max(len(text), 1)
    window = float(letters["window"])
    last_start = float(letters["last_start"])
    curve = letters["alpha_curve_object"]
    motions = []
    for index in range(count):
        start = 0.0 if count == 1 else last_start * index / (count - 1)
        local = _remap01(start, start + window, progress)
        target = curve.value(local * curve.all_frame) / 100.0
        alpha = 1.0 if target <= 0.0 else max(0.0, min(local / target, 1.0))
        angle = float(letters["rotate_deg"]) * (1.0 - (index + 1) / count) * (1.0 - local)
        motions.append({"alpha": alpha, "scale_x": math.cos(math.radians(angle))})
    width = float(letters.get("_line_width", 0.0))
    dx = float(letters["move_ratio"]) * width * (1.0 - progress)
    for motion in motions:
        motion["dx"] = dx
    return motions


def _remap01(a: float, b: float, x: float) -> float:
    if x < a:
        return 0.0
    if x > b:
        return 1.0
    return (x - a) / (b - a)


def _alpha_box(image: np.ndarray):
    ys, xs = np.where(image[:, :, 3] > 0.01)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _transform(image: np.ndarray, box, motion: dict) -> np.ndarray:
    """裁出这个字 → 横向缩放 → 透明度。返回裁切图（位置由 _blend 用 box+dx 放）。"""
    x0, y0, x1, y1 = box
    crop = image[y0:y1, x0:x1].copy()
    scale = max(float(motion["scale_x"]), 0.01)
    if abs(scale - 1.0) > 1e-3:
        width = max(1, int(round(crop.shape[1] * scale)))
        crop = cv2.resize(crop, (width, crop.shape[0]), interpolation=cv2.INTER_AREA)
    crop[:, :, 3] *= max(float(motion["alpha"]), 0.0)
    return crop


def _blend(canvas: np.ndarray, image: np.ndarray, box, motion: dict) -> None:
    """按"字的中心 + dx"放回去（缩放围绕字中心，和绕 Y 轴旋转一致）。"""
    x0, y0, x1, y1 = box
    cx = (x0 + x1) / 2.0 + float(motion["dx"])
    cy = (y0 + y1) / 2.0
    _paste(canvas, image, cx, cy)


def _paste(canvas: np.ndarray, image: np.ndarray, cx: float, cy: float) -> None:
    left = int(round(cx - image.shape[1] / 2.0))
    top = int(round(cy - image.shape[0] / 2.0))
    source_left, source_top = max(-left, 0), max(-top, 0)
    dest_left, dest_top = max(left, 0), max(top, 0)
    rows = min(image.shape[0] - source_top, canvas.shape[0] - dest_top)
    cols = min(image.shape[1] - source_left, canvas.shape[1] - dest_left)
    if rows <= 0 or cols <= 0:
        return
    source = image[source_top:source_top + rows, source_left:source_left + cols]
    target = canvas[dest_top:dest_top + rows, dest_left:dest_left + cols]
    alpha = source[:, :, 3:4]
    target[:, :, :3] = source[:, :, :3] * alpha + target[:, :, :3] * (1 - alpha)
    target[:, :, 3:4] = alpha + target[:, :, 3:4] * (1 - alpha)


def _read_rgba(path) -> np.ndarray | None:
    target = Path(path)
    if not target.is_file():
        return None
    try:
        buffer = np.fromfile(str(target), np.uint8)
    except OSError:
        return None
    image = cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3 or image.shape[2] != 4:
        return None
    return cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255.0
