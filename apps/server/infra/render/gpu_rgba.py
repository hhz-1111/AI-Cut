"""GPU 特效的 RGB/alpha 约定。

libplacebo 对半透明 texture 的采样和 CPU 的预乘 alpha 不一致（已实测）：
直接把 CPU 的 RGBA 喂进去，半透明边缘的 RGB 会变。可行做法是把**预乘 RGB 当
不透明画面**送 GPU，alpha 单独处理，最后按 `straight = premul / alpha` 合并。
"""

from pathlib import Path

import cv2
import numpy as np


def premultiplied_rgb(rgba: np.ndarray) -> np.ndarray:
    """直通 alpha RGBA(0..1) → 预乘 RGB(0..1)，可直接当不透明画面。"""
    out = rgba[:, :, :3].astype(np.float32) * rgba[:, :, 3:4]
    return np.clip(out, 0.0, 1.0)


def alpha_plane(rgba: np.ndarray) -> np.ndarray:
    """取 alpha 并复制到三通道，作为“不透明灰度画面”。"""
    alpha = np.clip(rgba[:, :, 3:4], 0.0, 1.0)
    return np.repeat(alpha, 3, axis=2)


def merge_rgb_alpha(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """预乘 RGB + alpha → 直通 RGBA；alpha≈0 的像素按黑色处理。"""
    a = np.clip(alpha[:, :, :1], 0.0, 1.0)
    safe = np.where(a > 1e-4, a, 1.0)
    straight = np.clip(rgb[:, :, :3] / safe, 0.0, 1.0)
    return np.dstack([straight, a]).astype(np.float32)


def combine_premultiplied(rgb: np.ndarray, alpha: np.ndarray,
                          clamp: bool = True) -> np.ndarray:
    """预乘 RGB + alpha → 预乘 RGBA（特效内部继续合成用，不做除法）。

    snow 必须 `RGB<=alpha`；gold 的 keep-light 允许 RGB 大于 alpha，传 clamp=False。
    """
    a = np.clip(alpha[:, :, :1], 0.0, 1.0)
    premul = np.clip(rgb[:, :, :3], 0.0, 1.0)
    if clamp:
        premul = np.minimum(premul, a)
    return np.dstack([premul, a]).astype(np.float32)


def write_rgba_png(path, rgba: np.ndarray) -> bool:
    """把 0..1 的直通 RGBA 写成 PNG（给 ffmpeg/GPU 输入）。

    走 imencode + write_bytes：cv2.imwrite 不认中文路径（项目里已有同样的坑）。
    """
    image = (np.clip(rgba, 0.0, 1.0) * 255).astype(np.uint8)
    ok, buffer = cv2.imencode(".png", cv2.cvtColor(image, cv2.COLOR_RGBA2BGRA))
    if not ok:
        return False
    Path(path).write_bytes(buffer.tobytes())
    return True


def read_rgba_png(path) -> np.ndarray | None:
    data = Path(path).read_bytes() if Path(path).is_file() else b""
    if not data:
        return None
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        return None
    if image.shape[2] == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    return cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255.0
