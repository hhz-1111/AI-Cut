"""新花字合成器的单元测试：渐变方向、多描边级联、贴图、内阴影。

都是纯 numpy，不跑 ffmpeg：直接给"距离场"数组，检查合成结果。
为什么要测：这三块以前没实现过，光靠导出帧验收太贵（每改一次要重新渲一帧），
先把"明显画错"的情况钉死。
"""

import numpy as np
import pytest

from server.domain.subtitle.huazi_style import HuaziGradient, HuaziLayer, HuaziOutline
from server.infra.render import huazi_stages

SDF_PX = 100.0
FONT_PX = 100.0


def solid(color, scale=0.0, **kwargs):
    offset = kwargs.pop("offset", (0.0, 0.0))
    return HuaziLayer(scale=scale, offset=offset, color=color, **kwargs)


def gradient_colors(colors, angle=-90.0):
    stops = tuple([0.0, 0.5, 1.0][:len(colors)])
    return HuaziGradient(colors=colors, percents=stops, controls=(), angle=angle)


def inside_field(rows=17, cols=17):
    """整块都在字里（距离 > 1）。"""
    return np.full((rows, cols), -50.0, np.float32)


def uv_of(shape):
    rows, cols = shape
    ys, xs = np.mgrid[0:rows, 0:cols].astype(np.float32)
    return xs / (cols - 1), ys / (rows - 1)


def target(layer, field=None, texture_root=None):
    field = inside_field() if field is None else field
    return huazi_stages._layer_target(field, layer, SDF_PX, FONT_PX, texture_root,
                                      uv_of(field.shape))


def test_渐变方向_引擎Y轴朝上_顶端是第一个色标():
    """angle -90 时位置 = v：v=0（顶）取第一个颜色，v=1（底）取第二个。

    引擎的 UV 是 Y 轴朝上，我们图里的 v 朝下，所以算位置时不加 v 的负号就会上下颠倒。
    """
    node = HuaziGradient(colors=("#FF0000", "#0000FF"), percents=(0.0, 1.0),
                         controls=(), angle=-90.0)
    u, v = uv_of((5, 5))
    image = huazi_stages.gradient_rgb(node, u, v)

    assert image[0, 2].argmax() == 0, "顶行应该是红色"
    assert image[-1, 2].argmax() == 2, "底行应该是蓝色"


def test_渐变三段色标_按停靠点过渡():
    node = HuaziGradient(colors=("#000000", "#00FF00", "#FF0000"),
                         percents=(0.0, 0.5, 1.0), controls=(0.25, 0.75),
                         angle=-90.0)
    u, v = uv_of((9, 3))
    image = huazi_stages.gradient_rgb(node, u, v)

    assert image[0, 1].max() < 0.25, "顶层接近黑色"
    assert image[4, 1, 1] > 0.4, "中间偏绿"
    assert image[-1, 1, 0] > 0.8, "底层应该是红色"


def test_一层里的段顺序和贴图门槛_和frag一致():
    layer = solid("#000000", scale=0.0, has_fill=False, outlines=(
        HuaziOutline(0.1, gradient_colors(("#111111",))),
        HuaziOutline(0.2, gradient_colors(("#222222",))),
        HuaziOutline(0.3, gradient_colors(("#333333",))),
    ))
    stages = huazi_stages._stages_of(layer)

    assert [stage["scale"] for stage in stages] == [0.1, 0.2, 0.3]
    assert [stage["need"] for stage in stages] == [2, 3, 4], "描边 1/2/3 的贴图门槛是 2/3/4"


def test_老样式没有渐变时_退化成一个主色加一个描边环():
    layer = solid("#F8F8FC", scale=0.0, outline_scale=0.01, outline_color="#000000")
    stages = huazi_stages._stages_of(layer)

    assert len(stages) == 2
    assert stages[0]["gradient"].colors == ("#F8F8FC",)
    assert stages[1]["gradient"].colors == ("#000000",)


def test_多层描边_外圈颜色留在外面_内圈不盖住填充():
    layer = solid("#FF0000", scale=0.0, outlines=(
        HuaziOutline(0.1, gradient_colors(("#000000",))),
        HuaziOutline(0.2, gradient_colors(("#FFFFFF",))),
    ))
    field = inside_field().copy()
    field[0, :] = 15.0  # 顶行距离 0.85：落在白描边区、黑描边区之外
    rgb, alpha = target(layer, field)

    assert rgb[8, 8, 0] > rgb[8, 8, 2], "字里应该是红色填充"
    assert alpha[0, 8] > 0.5, "白描边区应该有覆盖"
    assert rgb[0, 8, 2] > 0.8, "外圈应该是白色"


def test_贴图按alpha直通合成_透明区不解色(tmp_path):
    import cv2

    texture = np.zeros((16, 16, 4), np.uint8)
    texture[:, :, :3] = 255            # 白色纹理
    texture[:, 8:, 3] = 255            # 只有右半不透明
    (tmp_path / "t.png").write_bytes(cv2.imencode(".png", texture)[1].tobytes())

    layer = solid("#FF0000", scale=0.0, texture="t.png", texture_level=1)
    rgb, _ = target(layer, texture_root=tmp_path)

    assert rgb[8, 3, 0] > rgb[8, 3, 2], "左半透明区保持填充色（红）"
    assert rgb[8, 13, 2] > 0.8, "右半不透明区被贴图盖成白色"


def test_贴图层级不够时不动颜色(tmp_path):
    import cv2

    texture = np.zeros((8, 8, 4), np.uint8)
    texture[:, :, 3] = 255
    (tmp_path / "t.png").write_bytes(cv2.imencode(".png", texture)[1].tobytes())

    layer = solid("#FF0000", scale=0.0, texture="t.png", texture_level=0)
    rgb, _ = target(layer, texture_root=tmp_path)

    assert rgb[8, 8, 0] > 0.8 and rgb[8, 8, 2] < 0.2, "texture_level 不够就不该被贴图改色"


def test_内阴影会切掉位移方向上的alpha():
    layer = solid("#FF0000", scale=0.0, inner_shadow=True, offset=(0.2, 0.0))
    _, alpha_plain = target(solid("#FF0000", scale=0.0))
    _, alpha_inner = target(layer)

    assert alpha_inner[8, 0] <= alpha_plain[8, 0], "内阴影只会减 alpha，不会加"
    assert alpha_inner[8, 0] < 1.0


def test_compose_按数组顺序铺_后面的盖住前面的():
    from server.domain.subtitle.huazi_style import HuaziStyle

    bottom = solid("#FF0000", scale=0.2)
    top = solid("#0000FF", scale=0.0)
    style = HuaziStyle(id="t", name="测试", kind="sdf", font="特黑体",
                       layers=(bottom, top), unit_ratio=1.0, offset_ratio=1.0)
    out = huazi_stages.compose(inside_field(), style, FONT_PX)

    assert out[8, 8, 2] > out[8, 8, 0], "顶层蓝应该盖住底层红"
    assert out[0, 0, 3] == pytest.approx(1.0), "外扩大的层在边缘也应该有覆盖"
