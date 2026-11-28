"""整行特效烘焙缓存键（`RowEffectBaker.key_of`）的逐字段测试。

为什么单独一个文件：缓存键漏一个字段，用户看到的是"改了样式/换了素材，画面还是老的"
—— 出片和预览共用同一份烘焙帧，错一次会一直错到缓存被清掉。这里不画图、不编码，
只盯键：**改必失效、不改必命中**，一个输入字段一条。

为什么用真参数表（`config/text_effects.json`）：`preset.digest` / `assets.digest`
本身就是键的输入，用替身会把 digest 的真实行为测丢；只有要"把别的输入按住不动"
时才用替身。
"""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from server.domain.render.effect_models import RowEffectSpec
from server.domain.render.overlay_models import HuaziOverlaySpec
from server.domain.subtitle import SubtitleStyle
from server.infra.render.effect_assets import EffectAssets
from server.infra.render.effect_bake import RowEffectBaker
from server.infra.render.effect_params import load_effect_catalog

REPO_ROOT = Path(__file__).resolve().parents[1]
EFFECTS = REPO_ROOT / "config" / "text_effects.json"
FPS = Fraction(30, 1)

_STYLE = SubtitleStyle(size=40.0, x=90.0, y=160.0)


class _PlainLayers:
    """普通特效行的文字层替身：没有花字工厂，key_of 不会碰真实栅格。"""


class _PresetStub:
    """只剩 digest()/sequences 的替身：把 effect_id 之外的键输入按住不动。"""

    sequences: dict = {}

    def __init__(self, digest: str = "同指纹") -> None:
        self._digest = digest

    def digest(self) -> str:
        return self._digest


class _HuaziFactory:
    """生产里的花字工厂按（版本 + 文字 + 贴图指纹）算键；这里验它被带进烘焙键。"""

    def key_of(self, overlay) -> str:
        return f"huazi:{overlay.style_id}:{overlay.text}:{overlay.ink_height:.3f}"


class _BrokenHuaziFactory:
    def key_of(self, overlay) -> str:
        raise RuntimeError("花字栅格器坏了")


class _HuaziLayers(_PlainLayers):
    def __init__(self, factory) -> None:
        self.huazi_factory = factory


def make_spec(**overrides) -> RowEffectSpec:
    spec = RowEffectSpec(
        id="fx_test", effect_id="gold", text="默认文本", start_frame=0,
        end_frame=30, anim_frames=2, canvas_w=180, canvas_h=320,
        style=_STYLE, x=90, y=160, ink_height=40.0)
    return replace(spec, **overrides) if overrides else spec


def make_baker(catalog, cache_dir, assets=None, layers=None) -> RowEffectBaker:
    return RowEffectBaker(catalog, layers or _PlainLayers(),
                          assets or EffectAssets(cache_dir / "没有贴图"),
                          cache_dir / "cache", ffmpeg="ffmpeg", renderer=object())


def key_of(baker, spec, fps=FPS) -> str:
    return baker.key_of(spec, baker.catalog.get(spec.effect_id), fps)


def make_texture_assets(root: Path, preset) -> EffectAssets:
    """按 preset 的序列名造一套假贴图目录；digest 只看文件数量/大小/时间戳。"""
    for ref in preset.sequences.values():
        folder = root / ref.name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (ref.pattern % 0)).write_bytes(b"0" * 10)
    return EffectAssets(root)


def make_huazi_spec(text: str = "花字") -> RowEffectSpec:
    overlay = HuaziOverlaySpec(id="hz_test", style_id="gold", text=text,
                               start_frame=0, end_frame=30, ink_height=40.0,
                               x=90, y=160, canvas_w=180, canvas_h=320)
    return make_spec(huazi=overlay)


_STYLE_CHANGES = [
    ("size", 41.0),
    ("primary_color", "#F8DF11"),
    ("outline_color", "#FF0000"),
    ("outline_width", 9.5),
    ("shadow_depth", 2.0),
    ("bold", False),
    ("x", 45.0),
    ("y", 80.0),
    ("width_scale", 1.08),
    ("letter_spacing", 3.0),
]
_GEOMETRY_CHANGES = [("ink_height", 41.0), ("x", 91), ("y", 161)]
_HIGHLIGHT = ({"start": 0, "end": 1, "color": "#FF0000"},)
_HIGHLIGHT_CHANGES = [
    ("start", {"start": 1, "end": 2, "color": "#FF0000"}),
    ("end", {"start": 0, "end": 2, "color": "#FF0000"}),
    ("color", {"start": 0, "end": 1, "color": "#00FF00"}),
    ("outline_color", {"start": 0, "end": 1, "outline_color": "#0000FF"}),
    ("size_pct", {"start": 0, "end": 1, "size_pct": 120}),
    ("hidden", {"start": 0, "end": 1, "hidden": True}),
]


@pytest.fixture(scope="module")
def catalog():
    return load_effect_catalog(EFFECTS)


@pytest.fixture()
def baker(catalog, tmp_path):
    return make_baker(catalog, tmp_path)


class Test键的稳定性:
    def test_同参数两次算键一致_同值新对象也一致(self, baker):
        """键里混进 id/时间之类会变的东西，缓存永远不命中，每次预览都白烘。"""
        first = key_of(baker, make_spec())
        assert key_of(baker, make_spec()) == first
        # 前端每次请求都会把样式重建成新对象：同样的值还不能失效
        assert key_of(baker, make_spec(style=replace(_STYLE))) == first

    def test_特效修订号进了键_升版本后所有行失效(self, baker, monkeypatch):
        """算法/合成顺序改了却没升版本 → 旧帧被复用；这条盯住版本号真在键里。"""
        from server.infra.render import effect_bake

        before = {effect: key_of(baker, make_spec(effect_id=effect))
                  for effect in ("gold", "snow")}
        monkeypatch.setattr(effect_bake, "EFFECT_REVISION", "fx99")
        after = {effect: key_of(baker, make_spec(effect_id=effect))
                 for effect in ("gold", "snow")}
        assert all(after[effect] != before[effect] for effect in before)


class Test逐字段失效:
    def test_特效id单独进键_参数一样的两套特效不能撞(self, baker):
        """preset.digest 相同时 effect_id 必须自己区分，否则另一套特效吃错帧。"""
        stub = _PresetStub()
        one = baker.key_of(make_spec(effect_id="gold"), stub, FPS)
        two = baker.key_of(make_spec(effect_id="snow"), stub, FPS)

        assert one != two

    def test_特效参数表改了键就变(self, baker):
        """调参（曲线/强度）必须重烘，否则用户改了参数画面不动。"""
        preset = baker.catalog.get("gold")
        assert baker.key_of(make_spec(), preset, FPS) == key_of(baker, make_spec())

        tuned = replace(preset, params={**preset.params, "tuning": 1.0})

        assert baker.key_of(make_spec(), tuned, FPS) != key_of(baker, make_spec())

    def test_素材换了键就变_没换必须命中(self, catalog, tmp_path):
        """序列素材包/贴图目录换了必须重烘；没换时同参数必须命中。"""
        textures = tmp_path / "贴图"
        assets = make_texture_assets(textures, catalog.get("gold"))
        baker = make_baker(catalog, tmp_path / "缓存", assets=assets)
        before = key_of(baker, make_spec())
        assert key_of(baker, make_spec()) == before

        ref = next(iter(catalog.get("gold").sequences.values()))
        (textures / ref.name / (ref.pattern % 0)).write_bytes(b"0" * 11)

        assert key_of(baker, make_spec()) != before

    def test_文字和字体改了键就变(self, baker):
        base = key_of(baker, make_spec())

        assert key_of(baker, make_spec(text="换了字")) != base
        assert key_of(baker, make_spec(style=replace(_STYLE, font="宋体"))) != base

    @pytest.mark.parametrize("field, value", _STYLE_CHANGES,
                             ids=[field for field, _ in _STYLE_CHANGES])
    def test_样式每个字段改了键就变(self, baker, field, value):
        """`_style_key` 列了这些字段；漏一个，改字号/颜色/加粗就看不到变化。"""
        changed = replace(_STYLE, **{field: value})
        assert changed != _STYLE, "用例参数写成了同一个值，测试会静默失效"

        assert key_of(baker, make_spec(style=changed)) != key_of(baker, make_spec())

    @pytest.mark.parametrize("field, value", _GEOMETRY_CHANGES,
                             ids=[field for field, _ in _GEOMETRY_CHANGES])
    def test_文字层几何改了键就变(self, baker, field, value):
        """字墨迹高和文字中心是文字层栅格/裁切的输入，漏了会裁错区域。"""
        assert key_of(baker, make_spec(**{field: value})) != key_of(baker, make_spec())

    @pytest.mark.parametrize("field", ["canvas_w", "canvas_h"])
    def test_画布尺寸改了键就变(self, baker, field):
        """画布尺寸进键：否则换画布导出会复用旧尺寸的帧。"""
        base = make_spec()
        changed = replace(base, **{field: getattr(base, field) + 1})

        assert key_of(baker, changed) != key_of(baker, base)

    def test_动画帧数改了键就变(self, baker):
        """动画帧数决定烘焙几帧；不失效的话改时长后序列还是旧的。"""
        assert key_of(baker, make_spec(anim_frames=3)) != key_of(baker, make_spec())

    def test_帧率进键_二十九点九七不能和三十撞(self, baker):
        """帧率若被浮点化，29.97 和 30 会共用帧；键里必须是分子/分母形式。"""
        base = make_spec()
        thirty = key_of(baker, base, Fraction(30, 1))

        assert key_of(baker, base, Fraction(25, 1)) != thirty
        assert key_of(baker, base, Fraction(30000, 1001)) != thirty

    def test_预览采样进度进键(self, baker):
        """预览非均匀采样共用一份帧，结尾辉光会被采样跳帧切成硬切。"""
        uniform = key_of(baker, make_spec())
        dense = make_spec(preview_progress=(0.0, 0.25, 0.7, 1.0))

        assert key_of(baker, dense) != uniform
        assert key_of(baker, dense) == key_of(baker, replace(dense))
        other = replace(dense, preview_progress=(0.0, 0.3, 0.7, 1.0))
        assert key_of(baker, other) != key_of(baker, dense)


class Test花字和逐字覆盖:
    def test_花字行的键带花字指纹(self, catalog, tmp_path):
        """同样的文字/样式换别的花字必须重烘，否则两行花字会串图。"""
        baker = make_baker(catalog, tmp_path, layers=_HuaziLayers(_HuaziFactory()))
        first = key_of(baker, make_huazi_spec("花字"))

        assert first != key_of(baker, make_huazi_spec("别的花字"))
        assert first == key_of(baker, make_huazi_spec("花字"))
        assert first != key_of(baker, make_spec())

    def test_花字工厂坏了退化成弱指纹_还能区分文字(self, catalog, tmp_path):
        """栅格器异常不该挡住烘焙；弱指纹至少得区分不同花字，否则两行串图。"""
        baker = make_baker(catalog, tmp_path,
                           layers=_HuaziLayers(_BrokenHuaziFactory()))

        assert key_of(baker, make_huazi_spec("花字")) != key_of(
            baker, make_huazi_spec("别的花字"))
        assert key_of(baker, make_huazi_spec("花字")) == key_of(
            baker, make_huazi_spec("花字"))

    @pytest.mark.parametrize("field, item", _HIGHLIGHT_CHANGES,
                             ids=[field for field, _ in _HIGHLIGHT_CHANGES])
    def test_逐字高亮每个字段改了键就变(self, baker, field, item):
        """文字层按高亮上色；漏一个字段，选字颜色/透明改了画面不动。"""
        assert key_of(baker, make_spec(highlight=(item,))) != key_of(
            baker, make_spec(highlight=_HIGHLIGHT))

    def test_同样的逐字高亮命中缓存(self, baker):
        """同一条字幕反复预览时，高亮没变必须吃缓存，不能每次重画。"""
        copied = tuple(dict(item) for item in _HIGHLIGHT)

        assert key_of(baker, make_spec(highlight=copied)) == key_of(
            baker, make_spec(highlight=_HIGHLIGHT))
