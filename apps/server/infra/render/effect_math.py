"""整行特效的数学工具：采样、高斯模糊、alpha 合成。

全是纯 numpy/cv2，没有业务/文件概念，所以能单独测、能跨特效复用。

**内部统一用预乘 alpha**：剪映这几个 shader 的混合（Normal / ADD / Screen）都是按
预乘写的，先转成预乘再做合成，最后交给 PNG 前再转回直通（见 `to_straight`）。
"""

import cv2
import numpy as np


def sample(image: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """归一化 uv（0..1，夹边）→ 双线性采样。image 是 HxW 或 HxWxC。

    用 cv2.remap 而不是 numpy 四邻域索引：雪花每帧要采满 720p/1080p，
    这是烘焙里的第二大热点；remap 是 C++ 的，边缘复制语义和原来一致。
    """
    height, width = image.shape[:2]
    # GPU 双线性：像素中心在 (i+0.5)/W，所以 uv*W-0.5 才对得上；用 uv*(W-1) 会整体偏半个纹素
    map_x = np.clip(np.clip(u, 0.0, 1.0) * width - 0.5, 0.0, width - 1).astype(np.float32)
    map_y = np.clip(np.clip(v, 0.0, 1.0) * height - 0.5, 0.0, height - 1).astype(np.float32)
    return cv2.remap(image.astype(np.float32), map_x, map_y,
                     interpolation=cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)


def smoothstep(edge0, edge1, x):
    """GLSL smoothstep。edge0>edge1 时按 clamp((x-e)-...) 的反向斜坡算（照抄驱动行为）。"""
    span = np.asarray(edge1, np.float32) - np.asarray(edge0, np.float32)
    span = np.where(np.abs(span) < 1e-8, 1e-8, span)
    t = np.clip((np.asarray(x, np.float32) - np.asarray(edge0, np.float32)) / span, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def gaussian_axis(image: np.ndarray, axis: int, step_uv: float,
                  weights: list[float], center_weight: float = 1.0) -> np.ndarray:
    """单方向对称高斯（夹边）：offset = ±(k+1)*step_uv。

    对应剪映 `GlowGaussianBlurX/Y` 和 `blur1` 的累加循环：中心权重单独加一次。
    `center_weight` 不一定是 1（冰雪的 blur1/辉光用 normpdf(0,4)≈0.0997）。

    实现用 cv2.filter2D 而不是 numpy 平移累加：两者都是"移位加权和 + 边缘复制"，
    数学等价，但 filter2D 是 C++ 的，7 级辉光能快一个数量级；GPU 不可用时这是主路径。
    """
    height, width = image.shape[:2]
    total = float(center_weight) + 2.0 * float(sum(weights))
    span = width if axis == 0 else height
    shifts: dict[int, float] = {}
    for index, weight in enumerate(weights):
        shift = int(round((index + 1) * step_uv * span))
        if shift > 0:
            shifts[shift] = shifts.get(shift, 0.0) + float(weight) / total
    if not shifts:
        return image.astype(np.float32) * (float(center_weight) / total)

    max_shift = max(shifts)
    size = 2 * max_shift + 1
    kernel = np.zeros((size, 1), np.float32) if axis == 1 else np.zeros((1, size), np.float32)
    center = max_shift
    kernel.flat[center] = float(center_weight) / total
    for shift, weight in shifts.items():
        kernel.flat[center + shift] = weight
        kernel.flat[center - shift] = weight
    return cv2.filter2D(image.astype(np.float32), -1, kernel,
                        borderType=cv2.BORDER_REPLICATE)


def _shift_x(image: np.ndarray, shift: int) -> np.ndarray:
    """水平平移并夹边（剪映 u_borderType=1 = Replicate）。"""
    out = np.empty_like(image)
    width = image.shape[1]
    if abs(shift) >= width:
        out[:] = image[:, :1] if shift > 0 else image[:, -1:]
        return out
    if shift > 0:
        out[:, shift:] = image[:, :width - shift]
        out[:, :shift] = image[:, :1]
    else:
        shift = -shift
        out[:, :width - shift] = image[:, shift:]
        out[:, width - shift:] = image[:, -1:]
    return out


def _shift_y(image: np.ndarray, shift: int) -> np.ndarray:
    """垂直平移并夹边。"""
    out = np.empty_like(image)
    height = image.shape[0]
    if abs(shift) >= height:
        out[:] = image[:1] if shift > 0 else image[-1:]
        return out
    if shift > 0:
        out[shift:] = image[:height - shift]
        out[:shift] = image[:1]
    else:
        shift = -shift
        out[:height - shift] = image[shift:]
        out[height - shift:] = image[-1:]
    return out


def resize(image: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """缩放到 (宽, 高)。alpha 一起缩，和引擎的 RT 下采样一致。"""
    width, height = max(int(size[0]), 1), max(int(size[1]), 1)
    if image.shape[1] == width and image.shape[0] == height:
        return image
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)


def premultiply(rgba: np.ndarray) -> np.ndarray:
    """直通 alpha → 预乘 alpha。"""
    out = rgba.astype(np.float32).copy()
    out[:, :, :3] *= out[:, :, 3:4]
    return out


def to_straight(premultiplied: np.ndarray) -> np.ndarray:
    """预乘 → 直通 alpha（写 PNG 之前必须转）。"""
    alpha = premultiplied[:, :, 3:4]
    safe = np.where(alpha > 1e-4, alpha, 1.0)
    out = premultiplied.copy()
    out[:, :, :3] = np.clip(premultiplied[:, :, :3] / safe, 0.0, 1.0)
    return out


def over(dst: np.ndarray, src: np.ndarray) -> np.ndarray:
    """预乘 alpha 的普通叠加（src over dst）。"""
    return src + dst * (1.0 - src[:, :, 3:4])


def screen_rgb(dst: np.ndarray, src: np.ndarray) -> np.ndarray:
    """滤色混合（剪映 backDraw 的 ONE_MINUS_DST_COLOR/ONE）。"""
    out = dst.copy()
    out[:, :, :3] = src[:, :, :3] * (1.0 - dst[:, :, :3]) + dst[:, :, :3]
    out[:, :, 3:4] = src[:, :, 3:4] * (1.0 - dst[:, :, 3:4]) + dst[:, :, 3:4]
    return out


def screen_stack(layers: list[np.ndarray]) -> np.ndarray:
    """多张图做 `1-Π(1-x)` 合成（deep glow 的 7 级合成）。

    原地乘，避免每层都新建一张 720p/1080p 的中间图；这是烘焙里调用最多的合成。
    """
    result = 1.0 - np.clip(layers[0], 0.0, 1.0)
    buffer = np.empty_like(result)
    for layer in layers[1:]:
        np.clip(layer, 0.0, 1.0, out=buffer)
        np.subtract(1.0, buffer, out=buffer)
        np.multiply(result, buffer, out=result)
    np.subtract(1.0, result, out=result)
    return result
