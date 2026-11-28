"""金粉飘落的逐帧合成（按效果包参数，CPU numpy）。

公式来源：`docs/ANIM_GOLD_PACK.md`（每条都有文件→字段出处）。这里只做"把参数
套进公式"，不自己发明观感：
  · 遮罩：`maskDraw.frag` = 1 - WorldsMask.r（uv 压到中间 2/3）；
          `maskDraw1.frag` = 同一噪声 × 扫光带（只给金色辉光用），带子
          `smoothstep(p-1,p,x)*smoothstep(p+1,p,x)`，`p=u_progress*(行宽/行高)`；
  · 文字：文字纹理 × 遮罩通道（单行取 r 通道），预乘 alpha；
  · 辉光：7 级链式高斯 + Blend，两层（白 tint 内层半径 25 / 暖 tint 外层半径 174）；
  · 粒子：行矩形 ×10（横排再 ×1.3）的 quad，uv 放大 10 倍后按 `tim` 滚动，
          滤色混合、LZ 序列预乘 alpha。

坐标口径：画布像素；行矩形 = 这一行文字的墨迹框按横竖两个比例放大成引擎的字形框
（`TEXT_BOX_SCALE_X/Y`，实测标定，见常量处的说明）。竖排文字暂不支持
（本仓库字幕行都是横排，效果包 main.scene 的竖排只是它的演示模板）。
"""

import numpy as np

from .effect_math import (gaussian_axis, over, premultiply, resize, sample,
                          screen_rgb, screen_stack, smoothstep)

#: deep_glow 的 RT 是输出的一半（包里的 rt 文件 pecent=0.5）
GLOW_RT_SCALE = 0.5

#: 效果用的"文字框"相对墨迹框的放大比例（【实测标定】，不是效果包参数）。
#: `GenerateRectByGroup` 并的是**字形矩形**，含字身留白，比可见墨迹大，而且横竖不成
#: 比例：拿参考导出片 `D:\外快\01031\金粉黑底白字.mp4` / `金粉纯绿.mp4` 反推 ——
#: backDraw 的 uv 模型里粒子云尺寸只跟行框**高**成正比（行宽约掉了），拟合出高 ×1.384；
#: 横向靠粒子云质心随时间的漂移拟合出宽 ×1.096。等比 1.3 会让云高少 6.6%、
#: 整团偏高约 180px（量测见 workspace/reports/anim_effect/gold_visual.md）。
#: 换字体/字号时这两个比例会略变，属于"引擎运行时字框"的固有近似。
TEXT_BOX_SCALE_X = 1.096
TEXT_BOX_SCALE_Y = 1.384


def render_gold(preset, assets, text_rgba: np.ndarray, frame: int,
                frame_count: int, progress: float | None = None) -> np.ndarray:
    """一帧整行特效，返回直通 alpha 的整画布 RGBA（0~1）。"""
    params = preset.params
    if progress is None:
        progress = 0.0 if frame_count <= 1 else frame / float(frame_count - 1)
    box = effect_box(text_rgba)
    if box is None:
        return np.zeros_like(text_rgba)
    canvas_h, canvas_w = text_rgba.shape[:2]
    margin = glow_margin(preset)
    roi = expand_box(box, margin, canvas_w, canvas_h)
    text = premultiply(text_rgba[roi[1]:roi[3], roi[0]:roi[2]])
    local_box = (box[0] - roi[0], box[1] - roi[1],
                 box[2] - roi[0], box[3] - roi[1])
    mask_noise, mask_sweep = masks(preset, assets, local_box,
                                   roi[2] - roi[0], roi[3] - roi[1], progress)
    text_rt = text * mask_noise[:, :, None]
    clear_rt = text * mask_sweep[:, :, None]
    inner = deep_glow(preset, text_rt, _radius(preset, "inner", progress),
                      _intensity(preset, "inner", progress),
                      params["glow"]["inner"]["tint"], (canvas_w, canvas_h))
    outer = deep_glow(preset, clear_rt, _radius(preset, "outer", progress),
                      _intensity(preset, "outer", progress),
                      params["glow"]["outer"]["tint"], (canvas_w, canvas_h))
    layer = over(inner, outer)
    canvas = np.zeros((canvas_h, canvas_w, 4), np.float32)
    canvas[roi[1]:roi[3], roi[0]:roi[2]] = layer
    dust = particles(preset, assets, box, canvas_w, canvas_h, progress)
    return to_straight_keep_light(screen_rgb(canvas, dust))


def to_straight_keep_light(premixed: np.ndarray) -> np.ndarray:
    """预乘 → 直通 alpha，但不裁光。

    `Blend.frag` 允许输出 RGB 大于 alpha（gamma 空间模糊 + 7 级 screen 叠加会让白光辉光
    溢出 alpha），引擎是 `rgb + dst*(1-alpha)` 直接加到屏幕上。我们出片走 PNG 直通 alpha +
    ffmpeg overlay（= `rgb*alpha + dst*(1-alpha)`），按普通 `to_straight` 会把超出的光裁掉
    ——实测整片平均亮度少 12.6%、字外辉光环少 40%。所以把 alpha 抬到 RGB 峰值：光通量
    不变，只是辉光区对底图多遮几个百分点（参考片本来就是加光，这个近似是对的）。
    """
    peak = np.maximum(premixed[:, :, 3:4], premixed[:, :, :3].max(axis=2, keepdims=True))
    safe = np.where(peak > 1e-4, peak, 1.0)
    out = premixed.copy()
    out[:, :, :3] = np.clip(premixed[:, :, :3] / safe, 0.0, 1.0)
    out[:, :, 3] = np.clip(peak[:, :, 0], 0.0, 1.0)
    return out


def ink_box(text_rgba: np.ndarray):
    """文字墨迹框 (x0, y0, x1, y1)，右/下开区间。没有墨迹返回 None。"""
    ys, xs = np.where(text_rgba[:, :, 3] > 0.01)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def effect_box(text_rgba: np.ndarray):
    """效果用的文字框：墨迹框绕中心按横竖两个比例放大（模拟引擎的字形框）。"""
    ink = ink_box(text_rgba)
    if ink is None:
        return None
    x0, y0, x1, y1 = ink
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    half_w = (x1 - x0) * TEXT_BOX_SCALE_X / 2.0
    half_h = (y1 - y0) * TEXT_BOX_SCALE_Y / 2.0
    return (int(round(cx - half_w)), int(round(cy - half_h)),
            int(round(cx + half_w)), int(round(cy + half_h)))


def expand_box(box, margin: int, canvas_w: int, canvas_h: int):
    return (max(box[0] - margin, 0), max(box[1] - margin, 0),
            min(box[2] + margin, canvas_w), min(box[3] + margin, canvas_h))


def glow_margin(preset) -> int:
    """辉光最大模糊半径 ×1.6（7 级最外一层约 radius×1.5）+ 8px 余量。"""
    params = preset.params
    widest = 0.0
    for layer in ("inner", "outer"):
        curve_name = params["glow"][layer]["radius_curve"]
        scale = float(params["glow"][layer]["radius_scale"])
        curve = preset.curves[curve_name]
        top = max(curve.value(step) for step in np.linspace(0, curve.all_frame, 33))
        widest = max(widest, top * scale)
    return int(round(widest * 1.6)) + 8


def masks(preset, assets, box, canvas_w: int, canvas_h: int, progress: float):
    """两张遮罩（ROI 尺寸，0~1）：1-噪声 / 1-噪声×扫光带。"""
    params = preset.params
    x0, y0, x1, y1 = box
    width, height = max(x1 - x0, 1), max(y1 - y0, 1)
    ys, xs = np.mgrid[0:canvas_h, 0:canvas_w].astype(np.float32)
    u = (xs - x0) / width
    v = (ys - y0) / height
    inside = ((u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)).astype(np.float32)
    shrink = float(params["text_mask"]["shrink"])
    kira = _frame(preset, assets, "mask", progress)[:, :, 0]  # 只取 r 通道
    # 两张遮罩的噪声采样比例不同（文件原样）：
    #   maskDraw.frag（文字用）把 uv 缩到中间 2/3；maskDraw1.frag（扫光用）原样采样。
    noise_text = 1.0 - sample(kira, (u - 0.5) / shrink + 0.5, (v - 0.5) / shrink + 0.5)
    noise_sweep = 1.0 - sample(kira, u, v)
    aspect = width / float(height)
    up = progress * float(params["timeline"]["progress_gain"])
    edge = float(params["text_mask"]["edge"])
    position = up * aspect
    scaled_x = u * aspect
    band = (smoothstep(position - edge, position, scaled_x)
            * smoothstep(position + edge, position, scaled_x))
    return noise_text * inside, noise_sweep * band * inside


def _frame(preset, assets, key: str, progress: float) -> np.ndarray:
    ref = preset.sequences[key]
    timeline = preset.params["timeline"]
    gain = timeline["mask_frame_gain"] if key == "mask" else timeline["particle_frame_gain"]
    image = assets.frame(ref, min(int(progress * float(gain)), ref.last_index))
    if image is None:
        raise RuntimeError(f"金粉：序列 {ref.name} 没导入（跑 scripts/import_anim_assets.py）")
    return image


def _curve(preset, name: str, progress: float) -> float:
    curve = preset.curves[name]
    return curve.value(progress * float(preset.params["timeline"]["all_frame"]))


def _radius(preset, layer: str, progress: float) -> float:
    glow = preset.params["glow"][layer]
    return _curve(preset, glow["radius_curve"], progress) * float(glow["radius_scale"])


def _intensity(preset, layer: str, progress: float) -> float:
    glow = preset.params["glow"][layer]
    return _curve(preset, glow["intensity_curve"], progress) * float(glow["intensity_scale"])


def deep_glow(preset, source: np.ndarray, radius: float, intensity: float,
              tint, canvas_size: tuple[int, int]) -> np.ndarray:
    """7 级链式高斯 + Blend（预乘 alpha 输入输出）。

    `canvas_size` 是**整画布**尺寸：`setDeepGlowParams` 里的 xScale/yScale 按输出
    纹理算，跟 ROI 裁了多大无关（用 ROI 算会把模糊半径放大好几倍）。
    """
    if radius <= 0.0 or intensity <= 0.0:
        return source
    roi_h, roi_w = source.shape[:2]
    small = resize(source, (int(roi_w * GLOW_RT_SCALE), int(roi_h * GLOW_RT_SCALE)))
    current = small
    blurs = []
    for level in glow_levels(preset, radius, canvas_size[0], canvas_size[1]):
        current = _blur_gamma(current, 0, level["dx"] * _span_fix(canvas_size[0], roi_w),
                              level["weights"])
        current = _blur_gamma(current, 1, level["dy"] * _span_fix(canvas_size[1], roi_h),
                              level["weights"])
        blurs.append(resize(current, (roi_w, roi_h)))
    factor = np.power(max(intensity * 0.5, 0.0), 1.0 / 2.2)
    stacked = screen_stack([np.clip(blur * factor, 0.0, 1.0) for blur in blurs])
    glow = np.clip(stacked * max(factor, 1.0), 0.0, 1.0)
    glow[:, :, :3] *= np.asarray(tint, np.float32)
    return 1.0 - (1.0 - glow) * (1.0 - source)


def _span_fix(canvas: int, roi: int) -> float:
    """ROI 裁剪补偿：`gaussian_axis` 的步长是「相对当前图宽」，但 shader 的 dx 是
    「相对整画布 uv」。ROI 比画布窄多少，步长就要放大多少，否则模糊半径跟着 ROI 缩
    （1920 画布裁成 1290 的 ROI 时，辉光半径只有引擎的 67%）。
    """
    return canvas / float(max(roi, 1))


def _blur_gamma(image: np.ndarray, axis: int, step_uv: float,
                weights: list[float]) -> np.ndarray:
    """高斯 pass：RGB 在 gamma 2.2 空间模糊，alpha 线性（和 shader 一致）。"""
    rgb = np.power(np.clip(image[:, :, :3], 1e-6, 1.0), 2.2)
    blurred = gaussian_axis(np.dstack([rgb, image[:, :, 3:]]), axis, step_uv, weights)
    out = blurred.copy()
    out[:, :, :3] = np.power(np.clip(blurred[:, :, :3], 0.0, 1.0), 1.0 / 2.2)
    return out


def glow_levels(preset, radius: float, canvas_w: int, canvas_h: int) -> list[dict]:
    """setDeepGlowParams：半径 → 7 级 downSample/sample/dx/dy（原公式抄自 Lua）。"""
    glow = preset.params["glow"]
    base = max(min(canvas_w, canvas_h), max(canvas_w, canvas_h) / 2.0)
    normal = float(glow["normalization_size"])
    over = float(glow["radius_over_sigma"])
    down = [1.0, 1.0,
            min(max(radius / 128.0, 1.0), 2.0),
            min(max(radius / 64.0, 1.0), 4.0),
            max(radius / 32.0, 1.0), max(radius / 16.0, 1.0), max(radius / 8.0, 1.0)]
    samples = [radius / 16.0 * 0.125, radius / 16.0 * 0.25,
               radius / 16.0 / down[2] * 0.5, radius / 16.0 / down[3],
               radius / down[4] * 0.125, radius / down[5] * 0.25,
               radius / down[6] * 0.5]
    levels = []
    for level in range(7):
        count = samples[level]
        weights = [float(np.exp(-0.5 * ((step + 1) / count * over) ** 2))
                   for step in range(int(np.floor(count)))] if count > 0 else []
        levels.append({"dx": down[level] * (base / canvas_w) / normal,
                       "dy": down[level] * (base / canvas_h) / normal,
                       "weights": weights})
    return levels


def particles(preset, assets, box, canvas_w: int, canvas_h: int,
              progress: float) -> np.ndarray:
    """粒子层（预乘 RGBA）：行矩形 ×10/×13 quad，uv 放大 10 倍再按 tim 滚动。"""
    params = preset.params
    dust = params["particles"]
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    quad_w = (x1 - x0) * float(dust["quad_scale"][0])
    quad_h = (y1 - y0) * float(dust["quad_scale"][1])
    ys, xs = np.mgrid[0:canvas_h, 0:canvas_w].astype(np.float32)
    qx = (xs - (cx - quad_w / 2.0)) / quad_w
    qy = (ys - (cy - quad_h / 2.0)) / quad_h
    inside = ((qx >= 0) & (qx <= 1) & (qy >= 0) & (qy <= 1)).astype(np.float32)
    uv_scale = float(dust["uv_scale"])
    uvx = (qx - 0.5) * uv_scale + 0.5
    # 包里的 vert 有 `uv0.y = 1 - uv0.y`，但 LZ 的 `.png.meta` 是 `needFlipY = false`，
    # 这两处是配套的；我们的 `sample()` 用「v=0 = 数组第一行」，已经等价于翻过一次，
    # 再翻就翻回去了。拿绿幕参考片逐帧拟合：翻 MAE 68.9、不翻 43.9（同一几何）。
    uvy = (qy - 0.5) * uv_scale + 0.5
    aspect = (x1 - x0) / float(y1 - y0)
    seq_scale = np.array([aspect, 1.0], np.float32) / float(dust["seq_scale_div"])
    center = np.array(dust["scale_center"], np.float32)
    tim = progress * float(params["timeline"]["tim_gain"])
    offset_x, offset_y = dust["offset"]
    ux = (uvx - tim - center[0]) * seq_scale[0] + center[0] + float(offset_x)
    vy = (uvy - center[1]) * seq_scale[1] + center[1] - float(offset_y)
    return sample(_frame(preset, assets, "particles", progress), ux, vy) \
        * inside[:, :, None]
