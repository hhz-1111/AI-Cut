"""GPU 特效基础设施：预乘 RGB/alpha 分离 + libplacebo 单帧 shader。"""

import numpy as np
import pytest

from server.infra.render.gpu import current
from server.infra.render.gpu_rgba import (merge_rgb_alpha, premultiplied_rgb,
                                          read_rgba_png, write_rgba_png)
from server.infra.render.gpu_shader import run_png_shader

IDENTITY = """//!DESC identity
//!HOOK MAIN
//!BIND HOOKED
vec4 hook() { return HOOKED_tex(HOOKED_pos); }
"""

MULTIPASS = """//!DESC down
//!HOOK MAIN
//!BIND HOOKED
//!SAVE TMP
//!WIDTH HOOKED.w 0.5 *
//!HEIGHT HOOKED.h 0.5 *
vec4 hook() { return HOOKED_tex(HOOKED_pos); }
//!DESC up
//!HOOK MAIN
//!BIND TMP
vec4 hook() { return TMP_tex(TMP_pos); }
"""


def test_预乘rgb和alpha合并回去():
    rgba = np.zeros((4, 5, 4), np.float32)
    rgba[..., :3] = 0.8
    rgba[..., 3] = np.linspace(0.0, 1.0, 20).reshape(4, 5)
    rgb = premultiplied_rgb(rgba)
    back = merge_rgb_alpha(rgb, rgba[..., 3:])

    assert np.allclose(back[..., :3], np.where(rgba[..., 3:4] > 1e-4, 0.8, 0.0), atol=1e-3)
    assert np.allclose(back[..., 3], rgba[..., 3], atol=1e-6)


def test_单帧shader保留不透明rgb(tmp_path):
    if not current().available:
        pytest.skip("本机 libplacebo 不可用")
    rgba = np.zeros((16, 16, 4), np.float32)
    rgba[:, :, 0] = 0.8
    rgba[:, :, 1] = 0.2
    rgba[:, :, 2] = 0.1
    rgba[:, :, 3] = 1.0
    source = tmp_path / "in.png"
    target = tmp_path / "out.png"
    assert write_rgba_png(source, rgba)

    assert run_png_shader(source, target, IDENTITY)
    got = read_rgba_png(target)
    assert got is not None
    assert np.abs(got[..., :3] - rgba[..., :3]).max() <= 2 / 255


def test_多pass可以save降采样再采样(tmp_path):
    if not current().available:
        pytest.skip("本机 libplacebo 不可用")
    rgba = np.ones((32, 32, 4), np.float32)
    rgba[:, :, 3] = 1.0
    source = tmp_path / "in.png"
    target = tmp_path / "out.png"
    assert write_rgba_png(source, rgba)

    assert run_png_shader(source, target, MULTIPASS)
    got = read_rgba_png(target)
    assert got is not None
    assert got.shape == rgba.shape
    # 半分辨率再双线性放大，均匀色不应明显失真
    assert np.abs(got[..., :3] - 1.0).max() <= 2 / 255
