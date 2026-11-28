"""gold GPU deep_glow：单层对比 + 整帧原型。"""

import tempfile
from pathlib import Path

import numpy as np
import pytest

from server.infra.render import gold_effect as ge
from server.infra.render.effect_assets import EffectAssets
from server.infra.render.effect_params import load_effect_catalog
from server.infra.render.gpu import current
from server.infra.render.gpu_gold import deep_glow_hook, render_frame
from server.infra.render.gpu_rgba import read_rgba_png, write_rgba_png
from server.infra.render.gpu_shader import run_png_shader

ROOT = Path(__file__).resolve().parents[1]
PRESET = load_effect_catalog(ROOT / "config" / "text_effects.json").get("gold")


def _source():
    height, width = 240, 320
    yy, xx = np.mgrid[0:height, 0:width]
    mask = ((xx - width / 2) ** 2 / (width * 0.22) ** 2
            + (yy - height / 2) ** 2 / (height * 0.12) ** 2) < 1.0
    source = np.zeros((height, width, 4), np.float32)
    source[:, :, :3] = 1.0
    source[:, :, 3] = mask.astype(np.float32)
    return source


def test_gold_gpu单层deep_glow(tmp_path):
    if not current().available:
        pytest.skip("本机 libplacebo 不可用")
    source = _source()
    radius = ge._radius(PRESET, "inner", 0.5)
    intensity = ge._intensity(PRESET, "inner", 0.5)
    tint = PRESET.params["glow"]["inner"]["tint"]
    cpu = ge.deep_glow(PRESET, source, radius, intensity, tint,
                       (source.shape[1], source.shape[0]))
    opaque = np.ones_like(source)
    opaque[:, :, :3] = source[:, :, :3]
    src = tmp_path / "in.png"
    dst = tmp_path / "out.png"
    assert write_rgba_png(src, opaque)

    assert run_png_shader(src, dst, deep_glow_hook(
        PRESET, radius, intensity, tint, source.shape[1], source.shape[0]))
    got = read_rgba_png(dst)
    assert got is not None
    mask = cpu[:, :, 0] > 2 / 255
    # 修掉「空权重凭空模糊」后实测 0.000/255（以前阈值 5.0 是照着 bug 留的余量）。
    assert np.abs(got[:, :, :3] - cpu[:, :, :3])[mask].mean() * 255 < 1.0


def test_没有辉光时整层等于源图(tmp_path, monkeypatch):
    """progress=1.0 定格帧会走到 radius=0：CPU 直接返回源图，GPU 以前再屏合一次（亮 13.8%）。

    这一帧是动画播完后的定格帧，整行剩下的时间都在重复它，差一点都会被放大，
    所以这里要求逐像素相等，不用容差。
    """
    from server.infra.render import gpu_gold as gg

    monkeypatch.setattr(ge, "_radius", lambda *args, **kwargs: 0.0)
    source = np.zeros((8, 10, 4), np.float32)
    source[:, :, :3] = 0.4
    source[:, :, 3] = 0.4

    got = gg._layer(PRESET, source, "inner", 1.0, 10, 8, tmp_path)

    assert np.array_equal(got, source)


def test_gold_gpu整帧原型():
    if not (ROOT / "workspace" / "assets" / "jianying_textures").is_dir():
        pytest.skip("需要本机 workspace/assets/jianying_textures")
    if not current().available:
        pytest.skip("本机 libplacebo 不可用")
    assets = EffectAssets(ROOT / "workspace" / "assets" / "jianying_textures")
    source = _source()
    progress = 0.5
    cpu = ge.render_gold(PRESET, assets, source, 50, 101, progress)
    gpu = render_frame(PRESET, assets, source, progress, Path(tempfile.mkdtemp()))
    mask = cpu[:, :, 3] > 2 / 255
    diff = float(np.abs(gpu[:, :, :3] - cpu[:, :, :3])[mask].mean() * 255)
    # 以前 xfail（阈值 12）是因为 deep_glow_hook 的 gamma 幂 pass 不保零（整帧 4/255 雾、
    # 远环亮 5 倍）＋ 空权重那几级凭空多一次模糊；两个 bug 修掉后实测 1.42，按 H7 的
    # 2/255 线断言，别放宽。
    assert diff < 2.0
