"""整行特效的施工单：哪些行被挑出来、几何算得对不对、ASS 里被摘掉。"""

from fractions import Fraction
from pathlib import Path

import pytest

from server.domain.render.effect_layout import row_effect_specs
from server.domain.render.subtitle_animation import animation_of
from server.domain.render.subtitle_track import subtitle_lines_of
from server.domain.subtitle import AnimationSpec, SubtitleLine, SubtitleStyle
from server.domain.subtitle import load_catalog

REPO_ROOT = Path(__file__).resolve().parents[1]
ANIMATIONS = REPO_ROOT / "config" / "text_animations.json"
CANVAS = (1080, 1920)


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(ANIMATIONS)


def line(text="默认文本", effect="gold", frames=15, start=0, end=90):
    return SubtitleLine(start_frame=start, end_frame=end, text=text,
                        animation=AnimationSpec("gold_in", frames, effect))


def resolve(catalog, rows, canvas=CANVAS):
    resolver = animation_of({}, catalog, Fraction(30, 1), [], effects_usable=True)
    lines = subtitle_lines_of(_Timeline(rows), SubtitleStyle(), canvas, [],
                              animation_resolver=resolver)
    return lines


class _Timeline:
    def __init__(self, rows):
        self.subtitles = {"enabled": True, "lines": rows}
        self.fps = Fraction(30, 1)


class TestRowEffectSpecs:
    def test_特效行被挑出来_带几何(self):
        lines = [line()]
        specs = row_effect_specs(lines, SubtitleStyle(), CANVAS)
        assert len(specs) == 1
        spec = specs[0]
        assert spec.effect_id == "gold"
        assert spec.text == "默认文本"
        assert spec.anim_frames == 15
        assert spec.canvas_w == 1080 and spec.canvas_h == 1920
        assert spec.ink_height > 0
        assert spec.huazi is None

    def test_没绑特效的行不挑(self):
        plain = SubtitleLine(start_frame=0, end_frame=90, text="普通")
        assert row_effect_specs([plain], SubtitleStyle(), CANVAS) == []

    def test_特效行带花字时把花字图带上(self):
        from server.domain.subtitle.huazi_style import HuaziStyle

        from dataclasses import replace

        huazi = HuaziStyle(id="blue_red", name="蓝底红底", kind="sdf",
                           font="特黑体")
        item = replace(line(), huazi=huazi)
        specs = row_effect_specs([item], SubtitleStyle(), CANVAS)
        assert specs[0].huazi is not None
        assert specs[0].huazi.style_id == "blue_red"

    def test_两个特效行_id_不重复(self):
        specs = row_effect_specs([line(start=0, end=60), line(start=60, end=120)],
                                 SubtitleStyle(), CANVAS)
        assert len(specs) == 2
        assert specs[0].id != specs[1].id


class TestAnimationResolver:
    def test_可用时解析出_effect(self, catalog):
        resolver = animation_of({}, catalog, Fraction(30, 1), [], effects_usable=True)
        spec = resolver({"start_frame": 0, "end_frame": 90, "text": "x",
                         "animation": {"preset": "gold_in", "frames": 15}}, 90)
        assert spec is not None and spec.effect == "gold"

    def test_不可用时_effect_为空_退回老链路(self, catalog):
        resolver = animation_of({}, catalog, Fraction(30, 1), [], effects_usable=False)
        spec = resolver({"start_frame": 0, "end_frame": 90, "text": "x",
                         "animation": {"preset": "gold_in", "frames": 15}}, 90)
        assert spec is not None and spec.effect == ""

    def test_烘焙失败的行带_skip_时也退回老链路(self, catalog):
        resolver = animation_of({}, catalog, Fraction(30, 1), [],
                                effects_usable=True,
                                effect_skip=frozenset({(0, "x")}))
        spec = resolver({"start_frame": 0, "end_frame": 90, "text": "x",
                         "animation": {"preset": "gold_in", "frames": 15}}, 90)
        assert spec is not None and spec.effect == ""

    def test_普通动画不受影响(self, catalog):
        resolver = animation_of({}, catalog, Fraction(30, 1), [], effects_usable=True)
        spec = resolver({"start_frame": 0, "end_frame": 90, "text": "x",
                         "animation": {"preset": "fade_in", "frames": 15}}, 90)
        assert spec is not None and spec.effect == ""
