"""整行特效烘焙（真画图、真编码）：帧数、定格图、缓存键、缺素材退回。

素材是剪映缓存导入的本机资源（`workspace/assets/jianying_textures`），
没导入就跳过 —— 这个测试只验证接线和产物，不验证像不像。
"""

from fractions import Fraction
from pathlib import Path

import pytest

from server.domain.render.effect_models import RowEffectSpec
from server.domain.subtitle import SubtitleStyle
from server.infra.render.effect_assets import EffectAssets
from server.infra.render.effect_bake import RowEffectBaker
from server.infra.render.effect_chars import EffectTextLayers
from server.infra.render.effect_params import load_effect_catalog
from server.infra.render.effect_text import EffectTextRenderer

pytestmark = pytest.mark.render

REPO_ROOT = Path(__file__).resolve().parents[1]
EFFECTS = REPO_ROOT / "config" / "text_effects.json"
TEXTURES = REPO_ROOT / "workspace/assets/jianying_textures"
FONTS = REPO_ROOT / "assets/fonts"
CANVAS = (180, 320)
FPS = Fraction(30, 1)


@pytest.fixture(scope="module")
def components(tmp_path_factory):
    if not (TEXTURES / "gold_mask").is_dir() or not (TEXTURES / "gold").is_dir():
        pytest.skip("没导入剪映序列素材，跳过整行特效烘焙测试")
    catalog = load_effect_catalog(EFFECTS)
    renderer = EffectTextRenderer(FONTS)
    if not renderer.available():
        pytest.skip("没有 ffmpeg，跳过烘焙测试")
    assets = EffectAssets(TEXTURES)
    layers = EffectTextLayers(renderer)
    cache = tmp_path_factory.mktemp("effect_cache")
    return RowEffectBaker(catalog, layers, assets, cache)


def spec(effect="gold", text="默认文本", frames=2):
    return RowEffectSpec(
        id="fx_test", effect_id=effect, text=text, start_frame=0, end_frame=30,
        anim_frames=frames, canvas_w=CANVAS[0], canvas_h=CANVAS[1],
        style=SubtitleStyle(size=40.0, x=CANVAS[0] / 2, y=CANVAS[1] / 2),
        x=CANVAS[0] // 2, y=CANVAS[1] // 2, ink_height=40.0)


def test_金粉烘焙出帧序列和定格图(components):
    baked = components.bake(spec(), FPS)

    assert baked is not None
    assert baked.frame_count == 3           # anim_frames + 1（最后一帧是 progress=1）
    assert baked.video_path.is_file()
    assert baked.still_path.is_file()
    for index in range(baked.frame_count):
        assert baked.frame_path(index).is_file()
    assert baked.still_path.read_bytes() == baked.frame_path(2).read_bytes()


def test_第一帧和最后一帧不一样_说明真的在动(components):
    baked = components.bake(spec(), FPS)

    first = baked.frame_path(0).read_bytes()
    last = baked.frame_path(baked.frame_count - 1).read_bytes()

    assert first != last


def test_同一个参数第二次直接复用缓存(components):
    first = components.bake(spec(), FPS)
    second = components.bake(spec(), FPS)

    assert first.key == second.key
    assert first.video_path == second.video_path


def test_文字改了缓存键就变(components):
    first = components.bake(spec(text="默认文本"), FPS)
    second = components.bake(spec(text="别的字"), FPS)

    assert first.key != second.key


def test_缺素材时返回_None_不崩(components, tmp_path):
    empty = RowEffectBaker(components.catalog, components.text_layers,
                           EffectAssets(tmp_path / "没有素材"), tmp_path / "cache")
    assert empty.bake(spec(), FPS) is None


def test_冰雪也能烘出帧(components):
    pytest.importorskip("numpy")
    baked = components.bake(spec(effect="snow", frames=2), FPS)

    assert baked is not None
    assert baked.frame_count == 3
    assert baked.video_path.is_file()


def test_特效文字层的逐字颜色真画出来了():
    """P1-4：选字颜色在整行特效的文字层上也要生效（不是只有 ASS 行才有）。"""
    numpy = pytest.importorskip("numpy")
    renderer = EffectTextRenderer(FONTS)
    if not renderer.available():
        pytest.skip("没有 ffmpeg，跳过文字层测试")
    # size / x / y 都是 1080×1920 基准画布上的值；320 高的小画布上要放大才看得清
    style = SubtitleStyle(size=360.0, x=540.0, y=960.0, outline_width=0)
    highlight = ({"start": 0, "end": 1, "color": "#FF0000"},)

    image = renderer.whole_line("AB", style, CANVAS, highlight=highlight)

    assert image is not None
    mask = image[:, :, 3] > 0.3
    rgb = image[mask][:, :3]
    red = (rgb[:, 0] > rgb[:, 1] + 0.3) & (rgb[:, 2] < 0.4)
    white = rgb.min(axis=1) > 0.7
    assert int(red.sum()) > 20               # A 被染红
    assert int(white.sum()) > 20             # B 还是白字
    xs = numpy.where(mask)[1]
    assert xs[red].mean() < xs[white].mean()  # 红字在左边（A），白字在右边（B）


def test_不同高亮的文字层不共用缓存():
    pytest.importorskip("numpy")
    renderer = EffectTextRenderer(FONTS)
    if not renderer.available():
        pytest.skip("没有 ffmpeg，跳过文字层测试")
    style = SubtitleStyle(size=360.0, x=540.0, y=960.0, outline_width=0)
    red = renderer.whole_line("AB", style, CANVAS,
                              highlight=({"start": 0, "end": 1, "color": "#FF0000"},))
    plain = renderer.whole_line("AB", style, CANVAS)

    assert red is not None and plain is not None
    assert not (red == plain).all()
