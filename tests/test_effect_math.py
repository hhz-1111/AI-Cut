"""特效数学工具：高斯的 filter2D 实现要和原来的移位累加完全等价。"""

import numpy as np

from server.infra.render.effect_math import (
    _shift_x,
    _shift_y,
    gaussian_axis,
    sample,
    screen_stack,
)


def reference(image, axis, step_uv, weights, center_weight=1.0):
    total = float(center_weight) + 2.0 * float(sum(weights))
    out = image.astype(np.float32) * (float(center_weight) / total)
    span = image.shape[1] if axis == 0 else image.shape[0]
    for index, weight in enumerate(weights):
        shift = int(round((index + 1) * step_uv * span))
        if shift <= 0:
            continue
        shift_fn = _shift_x if axis == 0 else _shift_y
        out += shift_fn(image, shift) * (weight / total)
        out += shift_fn(image, -shift) * (weight / total)
    return out


def test_高斯两个方向都和移位累加等价():
    rng = np.random.default_rng(7)
    image = rng.random((37, 53, 4)).astype(np.float32)
    weights = [0.4, 0.2, 0.05]

    for axis in (0, 1):
        got = gaussian_axis(image, axis, 0.03, weights, center_weight=0.1)
        want = reference(image, axis, 0.03, weights, center_weight=0.1)
        assert np.allclose(got, want, atol=1e-6)


def test_没有可用移位时只保留中心权重():
    image = np.ones((8, 9, 4), np.float32)
    got = gaussian_axis(image, 0, 0.0, [0.5], center_weight=0.5)
    assert np.allclose(got, image * (0.5 / 1.5))


def test_滤色叠加与逐层公式等价():
    rng = np.random.default_rng(3)
    layers = [rng.random((11, 13, 4)).astype(np.float32) for _ in range(5)]
    want = np.zeros_like(layers[0])
    for layer in layers:
        want = 1.0 - (1.0 - want) * (1.0 - np.clip(layer, 0.0, 1.0))
    assert np.allclose(screen_stack(layers), want, atol=1e-6)


def test_双线性采样和四邻域公式等价():
    rng = np.random.default_rng(5)
    image = rng.random((9, 11, 4)).astype(np.float32)
    u = np.linspace(-0.1, 1.1, 11, dtype=np.float32)[None, :].repeat(9, 0)
    v = np.linspace(-0.1, 1.1, 9, dtype=np.float32)[:, None].repeat(11, 1)

    got = sample(image, u, v)

    height, width = image.shape[:2]
    px = np.clip(np.clip(u, 0.0, 1.0) * width - 0.5, 0.0, width - 1)
    py = np.clip(np.clip(v, 0.0, 1.0) * height - 0.5, 0.0, height - 1)
    x0 = np.floor(px).astype(np.int32)
    y0 = np.floor(py).astype(np.int32)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    fx, fy = (px - x0)[..., None], (py - y0)[..., None]
    top = image[y0, x0] * (1 - fx) + image[y0, x1] * fx
    bottom = image[y1, x0] * (1 - fx) + image[y1, x1] * fx
    want = top * (1 - fy) + bottom * fy
    assert np.allclose(got, want, atol=1e-5)
