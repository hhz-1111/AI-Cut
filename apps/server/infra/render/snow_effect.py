"""冰雪飘动的逐帧合成（按效果包参数，CPU numpy）。

公式来源：`docs/ANIM_SNOW_PACK.md`（每条都有文件→行号）。这里做的是
**文字层已经逐字变换完之后**的材质效果 + 雪花层：
  1. RGB 分离（`color_difference`）：红取自右、蓝取自左，错位 = `0.1×u_Intensity` × 文字框宽；
  2. 水平高斯（`blur1`）：`u_Strength = 曲线×0.2`，只沿 x 糊（竖排才沿 y）；
  3. 7 级辉光金字塔（40% RT，DownSample 2→64，GLOWSAMPLE 2/4，gamma 2.4）；
  4. `blend`：白辉光 + 冷蓝辉光 × 扫光椭圆遮罩，最后和模糊文字做屏合；
  5. 雪花：每行一块 16:9 quad（宽 = 1.3×文字框宽），贴 LZ 第 `floor(cp×86)` 帧。

文字层为什么不在这个文件里变换：普通字幕和花字的"每个字一张图"来源不同
（libass 栅格 / 花字逐字图），变换在 `effect_chars.py` 里统一做，这里只管材质。
"""

import numpy as np

from .effect_math import (gaussian_axis, over, premultiply, resize, sample,
                          screen_stack, smoothstep, to_straight)

#: 辉光金字塔的 RT 是输出的 40%（包里 rt 的 pecent=0.4）
GLOW_RT_SCALE = 0.4

#: 文字框外要留的余量：最外一层辉光半径 256px + 模糊量，再留一点。
GLOW_MARGIN = 320


def render_snow(preset, assets, text_rgba: np.ndarray, frame: int,
                frame_count: int, box=None, progress: float | None = None) -> np.ndarray:
    """一帧整行特效，返回直通 alpha 的整画布 RGBA（0~1）。

    `box` 是特效范围（雪花 quad / 辉光 / 扫光都按它算）。不传才退回逐帧墨迹框；
    剪映用的是「整行所有字」的框，逐字淡入时墨迹框会变小，必须由调用方传。
    """
    params = preset.params
    if progress is None:
        progress = 0.0 if frame_count <= 1 else frame / float(frame_count - 1)
    if box is None:
        box = ink_box(text_rgba)
    if box is None:
        return np.zeros_like(text_rgba)
    canvas_h, canvas_w = text_rgba.shape[:2]
    roi = expand_box(box, GLOW_MARGIN, canvas_w, canvas_h)
    local_box = (box[0] - roi[0], box[1] - roi[1], box[2] - roi[0], box[3] - roi[1])
    text = premultiply(text_rgba[roi[1]:roi[3], roi[0]:roi[2]])
    separated = rgb_separation(preset, text, local_box, progress)
    blurred = horizontal_blur(preset, separated, local_box, canvas_w, progress)
    material = blend(preset, blurred, local_box, canvas_w, canvas_h, progress)
    canvas = np.zeros((canvas_h, canvas_w, 4), np.float32)
    canvas[roi[1]:roi[3], roi[0]:roi[2]] = material
    sprite = snow_sprites(preset, assets, box, canvas_w, canvas_h, progress)
    return to_straight(over(canvas, sprite))


def expand_box(box, margin: int, canvas_w: int, canvas_h: int):
    return (max(box[0] - margin, 0), max(box[1] - margin, 0),
            min(box[2] + margin, canvas_w), min(box[3] + margin, canvas_h))


def ink_box(text_rgba: np.ndarray):
    ys, xs = np.where(text_rgba[:, :, 3] > 0.01)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def rgb_separation(preset, text: np.ndarray, box, progress: float) -> np.ndarray:
    """`color_difference`：红/蓝各偏一段再拼回来（alpha 取三通道最大）。"""
    params = preset.params["text"]["rgb_separation"]
    amount = curve(preset, params["curve"], progress) * float(params["scale"])
    width = max(box[2] - box[0], 1)
    offset = 0.1 * amount * width
    red = _sample_shift(text, offset, "r")
    green = text[:, :, 1]
    blue = _sample_shift(text, -offset, "b")
    alpha = np.maximum(text[:, :, 3], np.maximum(
        _sample_shift(text, offset, "a"), _sample_shift(text, -offset, "a")))
    out = np.dstack([red, green, blue, alpha]).astype(np.float32)
    return out


def _sample_shift(text: np.ndarray, offset_px: float, channel: str) -> np.ndarray:
    """沿 x 平移采样一通道（夹边）。"""
    from .effect_math import _shift_x

    shifted = _shift_x(text, int(round(offset_px)))
    index = {"r": 0, "g": 1, "b": 2, "a": 3}[channel]
    return shifted[:, :, index]


def horizontal_blur(preset, text: np.ndarray, box, canvas_w: int,
                    progress: float) -> np.ndarray:
    """`blur1`：只沿 x 的高斯（权重 normpdf(i/u_Strength*13, sigma=4)）。"""
    params = preset.params["text"]["blur"]
    strength = _strength(preset, progress)
    if strength < 1.0:
        return text
    step_px = float(params["steps"]) * canvas_w / float(params["ref_width"])
    weights = []
    for index in range(1, int(np.floor(strength)) + 1):
        weights.append(_norm_pdf(index / strength * 13.0, 4.0))
    total = _norm_pdf(0.0, 4.0) + 2.0 * float(sum(weights))
    accumulated = text.astype(np.float32) * (_norm_pdf(0.0, 4.0) / total)
    for index, weight in enumerate(weights):
        shift = int(round((index + 1) * step_px))
        if shift <= 0:
            continue
        accumulated += _shift(text, shift) * (weight / total)
        accumulated += _shift(text, -shift) * (weight / total)
    return accumulated.astype(np.float32)


def _strength(preset, progress: float) -> float:
    params = preset.params["text"]["blur"]
    from .effect_params import curve_value

    curve_frame = progress * float(preset.curves[params["curve"]].all_frame)
    return curve_value(preset.curves[params["curve"]], curve_frame) * float(params["scale"])


def _norm_pdf(value: float, sigma: float) -> float:
    return float(np.exp(-0.5 * (value / sigma) ** 2))


def _shift(image: np.ndarray, shift: int) -> np.ndarray:
    from .effect_math import _shift_x

    return _shift_x(image, shift)


def blend(preset, text: np.ndarray, box, canvas_w: int, canvas_h: int,
          progress: float) -> np.ndarray:
    """7 级辉光 + 扫光椭圆遮罩，和模糊文字做屏合。"""
    params = preset.params["text"]["glow"]
    blurs = glow_pyramid(preset, text, canvas_w, canvas_h)
    outer = _glow_color(blurs, _glow_intensity(preset, "outer", progress),
                        params["outer"]["tint"])
    inner = _glow_color(blurs, _glow_intensity(preset, "inner", progress),
                        params["inner"]["tint"])
    mask = sweep_mask(preset, box, progress, text.shape[1], text.shape[0])
    glow = outer + inner * mask[:, :, None]
    glow = np.clip(glow, 0.0, 1.0)
    return 1.0 - (1.0 - glow) * (1.0 - text)


def glow_pyramid(preset, text: np.ndarray, canvas_w: int,
                 canvas_h: int) -> list[np.ndarray]:
    """7 级链式高斯（40% RT），每级返回整画布尺寸的模糊图。"""
    params = preset.params["text"]["glow"]
    height, width = text.shape[:2]
    small = resize(text, (int(width * GLOW_RT_SCALE), int(height * GLOW_RT_SCALE)))
    current = small
    blurs = []
    for level in params["levels"]:
        current = _blur_gamma(current, 0, float(level["down_sample"]) * GLOW_RT_SCALE,
                              int(level["samples"]), float(params["gamma"]))
        current = _blur_gamma(current, 1, float(level["down_sample"]) * GLOW_RT_SCALE,
                              int(level["samples"]), float(params["gamma"]))
        blurs.append(resize(current, (width, height)))
    return blurs


def _blur_gamma(image: np.ndarray, axis: int, step_px: float, samples: int,
                gamma: float) -> np.ndarray:
    """gamma 域内的高斯 pass（step 是当前分辨率下的像素）。

    gamma 必须作用在 vec4 上（shader 原文是 `pow(curColor, vec4(gamma))`），
    只 gamma RGB 会把低 alpha 的辉光压低一个数量级。
    """
    weights = [_norm_pdf(index / samples * 16.0, 4.0) for index in range(1, samples + 1)]
    powered = np.power(np.clip(image, 1e-6, 1.0), gamma)
    span = image.shape[1] if axis == 0 else image.shape[0]
    blurred = gaussian_axis(powered, axis, step_px / span, weights,
                            center_weight=_norm_pdf(0.0, 4.0))
    return np.power(np.clip(blurred, 0.0, 1.0), 1.0 / gamma)


def _glow_color(blurs: list[np.ndarray], intensity: float, tint) -> np.ndarray:
    """`getGlowCol`：7 张模糊图先乘 intensity 再屏合。"""
    factor = np.power(max(intensity * 0.5, 0.0), 1.0 / 2.4)
    # 不在这里逐张 clip：screen_stack 内部会 clip，一次少 7 次全画布裁剪。
    stacked = screen_stack([blur * factor for blur in blurs])
    glow = np.clip(stacked * max(factor, 1.0), 0.0, 1.0)
    glow[:, :, :3] *= np.asarray(tint, np.float32)
    return glow


def _glow_intensity(preset, layer: str, progress: float):
    glow = preset.params["text"]["glow"][layer]
    from .effect_params import curve_value

    curve = preset.curves[glow["curve_intensity"]]
    return curve_value(curve, progress * curve.all_frame) * float(glow["scale"])


def sweep_mask(preset, box, progress: float, roi_w: int, roi_h: int) -> np.ndarray:
    """扫光椭圆遮罩：中心 x = offset 曲线，横排分支（y 对称）。

    `box` 是文字框在 ROI 里的坐标；遮罩铺满整个 ROI（辉光会溢出文字框）。
    """
    params = preset.params["text"]["sweep"]
    from .effect_params import curve_value

    curve = preset.curves[params["curve"]]
    offset = curve_value(curve, progress * curve.all_frame)
    width = max(box[2] - box[0], 1)
    height = max(box[3] - box[1], 1)
    ys, xs = np.mgrid[0:roi_h, 0:roi_w].astype(np.float32)
    u = (xs - box[0]) / width
    v = (ys - box[1]) / height
    aspect = width / float(height)
    dx = (u - offset) * aspect
    dy = v - 0.5
    distance = np.sqrt(dx * dx + dy * dy) * float(params["scale_start"])
    return smoothstep(1.0, 0.0, distance)


def snow_sprites(preset, assets, box, canvas_w: int, canvas_h: int,
                 progress: float) -> np.ndarray:
    """雪花层：16:9 quad（宽 1.3×行矩形宽），贴 LZ 第 floor(cp×86) 帧。

    只在 quad 的 ROI 里采样：以前对整张 720p/1080p 画布做 uv 采样再乘 inside，
    quad 通常只占画布一小块，整张采是白费。
    """
    sprite = preset.params["sprite"]
    ref = preset.sequences["particles"]
    gain = float(preset.params["timeline"]["seq_frame_gain"])
    frame = assets.frame(ref, min(int(progress * gain), ref.last_index))
    if frame is None:
        return np.zeros((canvas_h, canvas_w, 4), np.float32)
    width = (box[2] - box[0]) * float(sprite["extra_scale"])
    height = width / float(sprite["seq_aspect"])
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    x0, y0 = cx - width / 2.0, cy - height / 2.0
    left, top = max(0, int(np.floor(x0))), max(0, int(np.floor(y0)))
    right = min(canvas_w, int(np.ceil(x0 + width)))
    bottom = min(canvas_h, int(np.ceil(y0 + height)))
    canvas = np.zeros((canvas_h, canvas_w, 4), np.float32)
    if right <= left or bottom <= top:
        return canvas
    ys, xs = np.mgrid[top:bottom, left:right].astype(np.float32)
    u = (xs - x0) / width
    v = (ys - y0) / height
    inside = ((u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)).astype(np.float32)
    canvas[top:bottom, left:right] = sample(frame, u, v) * inside[:, :, None]
    return canvas


def curve(preset, name: str, progress: float) -> float:
    from .effect_params import curve_value

    curve_obj = preset.curves[name]
    return curve_value(curve_obj, progress * curve_obj.all_frame)
