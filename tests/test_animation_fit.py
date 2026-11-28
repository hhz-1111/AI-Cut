"""字幕动画时长对齐剪映：最长 = 这一行的时长，最短 = 0 帧。

用户实测剪映：一行 3 秒，动画最长就是 3 秒、最短 0 秒。这里把新口径锁死，
免得以后又把"给字幕留 6 帧完整显示"的老规则加回来。

0 帧的含义是"选了预设、时长 0 秒"：时间轴要原样保留 preset+frames=0，
渲染时同没动画（不走 ASS 动画，也不进整行特效烘焙层）。
"""

from fractions import Fraction
from pathlib import Path

import pytest

from server.domain.render.subtitle_animation import animation_of
from server.domain.subtitle import (
    AnimationPolicy,
    AnimationSpec,
    fit_to_line,
    load_catalog,
)

FPS30 = Fraction(30, 1)
CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"


class TestFitToLine:
    policy = AnimationPolicy()

    def test_三秒行_显式90帧原样保留(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入", frames=90),
                                    FPS30, 90, self.policy)

        assert spec.frames == 90
        assert spec.preset == "弹入"
        assert warning == ""

    def test_三秒行_200帧夹到90并提醒(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入", frames=200),
                                    FPS30, 90, self.policy)

        assert spec.frames == 90
        assert "太长" in warning
        assert "90 帧" in warning

    def test_行时长不再减稳定显示帧(self):
        # 老口径会夹成 90-6=84；新口径直接铺满整行
        spec, _warning = fit_to_line(AnimationSpec(preset="弹入", frames=600),
                                     FPS30, 90, self.policy)

        assert spec.frames == 90

    def test_没有最短时长_3帧就是3帧(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入", frames=3),
                                    FPS30, 90, self.policy)

        assert spec.frames == 3
        assert warning == ""

    def test_没写frames用预设默认再夹进行时长(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入"), FPS30, 60, self.policy)

        assert spec.frames == 15          # 0.5s @30fps
        assert warning == ""

    def test_默认时长超过整行也会被夹短(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入"), FPS30, 10, self.policy)

        assert spec.frames == 10
        assert "太长" in warning

    def test_预设和策略的秒数上限都不再夹时长(self):
        # frames=90 + 行 90 帧：老口径会被 policy.max_sec(0.7s=21帧) 夹成 21
        spec, warning = fit_to_line(AnimationSpec(preset="弹入", frames=90),
                                    FPS30, 90, self.policy,
                                    preset_default_sec=Fraction(1, 2),
                                    preset_max_sec=Fraction(6, 5))

        assert spec.frames == 90
        assert warning == ""

    def test_600帧防爆上限还在(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入", frames=700),
                                    FPS30, 900, self.policy)

        assert spec.frames == 600
        assert "600 帧" in warning


class TestZeroFrames:
    """frames=0：时间轴保留预设，但渲染是静态字幕。"""

    def test_from_dict保留0和预设(self):
        spec = AnimationSpec.from_dict({"preset": "金粉飘落", "frames": 0})

        assert spec.frames == 0
        assert spec.preset == "金粉飘落"
        assert spec.to_dict() == {"preset": "金粉飘落", "frames": 0}
        assert spec.is_none is True

    @pytest.fixture(scope="module")
    def catalog(self):
        return load_catalog(CONFIG)

    def _gold_frames(self, catalog, frames, line_frames=90):
        resolver = animation_of({}, catalog, FPS30, [], effects_usable=True)
        return resolver({"start_frame": 0, "end_frame": line_frames, "text": "金粉",
                         "animation": {"preset": "gold_in", "frames": frames}},
                        line_frames)

    def test_0帧不进烘焙层(self, catalog):
        # 解析出来就是 None（同没动画），effect 根本没机会挂上，不会去烘 0 帧
        assert self._gold_frames(catalog, 0) is None

    def test_有帧数才挂effect(self, catalog):
        spec = self._gold_frames(catalog, 30)

        assert spec is not None
        assert spec.frames == 30
        assert spec.effect == "gold"


class TestInvalidFrames:
    """负数和非法帧数的报错口径不变（说清是帧数不对）。"""

    def test_负数是非法(self):
        with pytest.raises(ValueError, match="0~600"):
            AnimationSpec.from_dict({"preset": "弹入", "frames": -1})

    def test_超上限是非法(self):
        with pytest.raises(ValueError, match="0~600"):
            AnimationSpec.from_dict({"preset": "弹入", "frames": 601})

    def test_小数是非法(self):
        with pytest.raises(ValueError, match="帧数要是整数"):
            AnimationSpec.from_dict({"preset": "弹入", "frames": 15.5})

    def test_布尔值是非法(self):
        with pytest.raises(ValueError, match="帧数要是整数"):
            AnimationSpec.from_dict({"preset": "弹入", "frames": True})
