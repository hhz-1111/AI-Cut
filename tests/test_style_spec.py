"""工程级字幕样式 spec：默认值、归一化字段、非法值、到渲染样式的映射。

重点盯两件事：
  1. 默认值必须等于现有实测那套（老工程 / 没改样式的工程，画面不能变）
  2. 非法值不能静默吞掉（写错了要让人知道，而不是悄悄出片成另一个样子）
"""

from types import SimpleNamespace

import pytest

from server.domain.subtitle import (
    StyleTemplate,
    SubtitleStyle,
    SubtitleStyleSpec,
    style_for_render,
    style_from_timeline,
)

NATIVE_CANVAS = (720, 1280)


def timeline_with(spec) -> SimpleNamespace:
    """只需要 `timeline.subtitles`，不用造整份时间轴。"""
    subtitles = {"enabled": True, "lines": []}
    if spec is not None:
        subtitles["style"] = spec
    return SimpleNamespace(subtitles=subtitles)


class TestDefaults:
    def test_默认值就是约定的那一套(self):
        spec = SubtitleStyleSpec()

        assert spec.font == "特黑体"
        assert spec.size_pct == 4.375
        assert spec.bold is True
        assert spec.color == "#FFFFFF"
        assert spec.outline_color == "#000000"
        assert spec.outline_pct == 0.4297
        assert spec.shadow_pct == 0.0
        assert spec.position_x == 0.5083
        assert spec.position_y == 0.66
        assert spec.width_scale == 1.0
        assert spec.letter_spacing_pct == 0.0
        assert spec.box_enabled is False
        assert spec.box_color == "#000000"
        assert spec.box_alpha == 128
        assert spec.box_radius_pct == 18.0

    def test_默认值和现有模板只差垂直位置(self):
        """字号/描边/水平位置仍等于老模板；垂直位置按用户要求上调到 0.66。"""
        by_spec = SubtitleStyleSpec().to_style(NATIVE_CANVAS)
        by_template = StyleTemplate().to_style()

        rendered, outline, scale_x, spacing, x, y = by_spec.scaled_values(NATIVE_CANVAS)
        assert rendered == 94
        assert outline == pytest.approx(5.5, abs=0.01)
        assert scale_x == 100
        assert spacing == 0
        assert x == pytest.approx(366, abs=0.01)
        assert y == pytest.approx(845, abs=1)
        # 老模板保持 901（老工程没存样式时画面不变），默认 spec 比它高约 56px
        old_y = by_template.scaled_values(NATIVE_CANVAS)[5]
        assert old_y == pytest.approx(901, abs=0.01)
        assert old_y - y == pytest.approx((0.7039 - 0.66) * 1280, abs=1)

    def test_默认值映射到基准画布(self):
        style = SubtitleStyleSpec().to_style()

        assert style.font == "特黑体"
        assert style.size == pytest.approx(84.0)
        assert style.x == pytest.approx(0.5083 * 1080)
        assert style.y == pytest.approx(0.66 * 1920)
        assert style.outline_width == pytest.approx(8.25024)
        assert style.shadow_depth == 0
        assert style.letter_spacing == 0
        assert style.width_scale == 1.0
        assert style.bold is True
        assert style.primary_color == "#FFFFFF"
        assert style.outline_color == "#000000"
        assert style.opaque_box is False
        assert style.box_color == "#000000"
        assert style.box_alpha == 128
        # 圆角按墨迹高算：18% × 84 = 15.12，不是按画面高度（1920）
        assert style.box_radius == pytest.approx(15.12)


class TestToStyle:
    def test_百分比字段按画面高度换算(self):
        spec = SubtitleStyleSpec(size_pct=8.75, outline_pct=1.0,
                                 shadow_pct=0.5, letter_spacing_pct=0.25)
        style = spec.to_style()

        assert style.size == pytest.approx(8.75 / 100 * 1920)
        assert style.outline_width == pytest.approx(1.0 / 100 * 1920)
        assert style.shadow_depth == pytest.approx(0.5 / 100 * 1920)
        assert style.letter_spacing == pytest.approx(0.25 / 100 * 1920)

    def test_位置按相对坐标换算(self):
        style = SubtitleStyleSpec(position_x=0.25, position_y=0.5).to_style()

        assert style.x == pytest.approx(0.25 * 1080)
        assert style.y == pytest.approx(0.5 * 1920)

    def test_底框字段原样传(self):
        style = SubtitleStyleSpec(box_enabled=True, box_color="#101010",
                                  box_alpha=200).to_style()

        assert style.opaque_box is True
        assert style.box_color == "#101010"
        assert style.box_alpha == 200

    def test_圆角按字墨迹高换算(self):
        """圆角口径是"占墨迹高的百分比"，不是占画面高度 —— 换字号比例才不变。"""
        style = SubtitleStyleSpec(size_pct=8.75, box_radius_pct=20).to_style()

        assert style.box_radius == pytest.approx(20 / 100 * 8.75 / 100 * 1920)

    def test_圆角跟着画布缩放(self):
        style = SubtitleStyleSpec(box_radius_pct=30).to_style()
        small = style.box_radius_at((720, 1280))
        large = style.box_radius_at((1080, 1920))

        assert small == pytest.approx(large * 2 / 3)

    def test_换画布时按比例缩放(self):
        style = SubtitleStyleSpec(size_pct=4.375).to_style()
        small, _, _, _, _, _ = style.scaled_values((720, 1280))
        large, _, _, _, _, _ = style.scaled_values((1080, 1920))

        assert large == pytest.approx(small * 1.5, abs=1)


class TestFromDict:
    def test_往返稳定(self):
        spec = SubtitleStyleSpec(size_pct=6.5, color="#F8DF11", box_enabled=True,
                                 box_alpha=200, box_radius_pct=30, position_x=0.3)

        assert SubtitleStyleSpec.from_dict(spec.to_dict()) == spec
        assert spec.to_dict()["box_radius_pct"] == 30

    def test_只给一部分字段_其余用默认(self):
        spec = SubtitleStyleSpec.from_dict({"size_pct": 6.0, "bold": False})

        assert spec.size_pct == 6.0
        assert spec.bold is False
        assert spec.color == "#FFFFFF"

    def test_颜色归一化成大写带井号(self):
        spec = SubtitleStyleSpec.from_dict({"color": "ff0000",
                                            "outline_color": "#00ff00"})

        assert spec.color == "#FF0000"
        assert spec.outline_color == "#00FF00"

    def test_None_就是默认(self):
        assert SubtitleStyleSpec.from_dict(None) == SubtitleStyleSpec()

    def test_不认识的字段要报错(self):
        with pytest.raises(ValueError, match="不认识的字段"):
            SubtitleStyleSpec.from_dict({"fontsize": 94})

    @pytest.mark.parametrize("bad", ["#FFF", "红色", "#GGGGGG", "#1234567", ""])
    def test_颜色写错了要报错(self, bad):
        with pytest.raises(ValueError, match="颜色"):
            SubtitleStyleSpec.from_dict({"color": bad})

    def test_不是对象要报错(self):
        with pytest.raises(ValueError, match="对象"):
            SubtitleStyleSpec.from_dict([1, 2])

    @pytest.mark.parametrize("bad", ["很大", None, {}])
    def test_数字字段给非数字要报错(self, bad):
        with pytest.raises(ValueError, match="数字"):
            SubtitleStyleSpec.from_dict({"size_pct": bad})

    @pytest.mark.parametrize("spec", [
        {"size_pct": 0.4}, {"size_pct": 20.1},
        {"outline_pct": -0.1}, {"outline_pct": 5.1},
        {"position_x": -0.01}, {"position_x": 1.01},
        {"position_y": -0.01}, {"position_y": 1.01},
    ])
    def test_范围越界要报错(self, spec):
        with pytest.raises(ValueError):
            SubtitleStyleSpec.from_dict(spec)

    @pytest.mark.parametrize("bad", [-0.1, 50.1])
    def test_底框圆角越界要说清字段(self, bad):
        with pytest.raises(ValueError, match="底框圆角"):
            SubtitleStyleSpec.from_dict({"box_radius_pct": bad})

    def test_底框圆角不是数字要报错(self):
        with pytest.raises(ValueError, match="数字"):
            SubtitleStyleSpec.from_dict({"box_radius_pct": "很圆"})

    @pytest.mark.parametrize("good", [0, 18, 50])
    def test_底框圆角边界值放行(self, good):
        assert SubtitleStyleSpec.from_dict({"box_radius_pct": good}).box_radius_pct == good

    @pytest.mark.parametrize("bad", [-1, 256, 12.5])
    def test_底框透明度不合法要报错(self, bad):
        with pytest.raises(ValueError, match="底框透明度"):
            SubtitleStyleSpec.from_dict({"box_alpha": bad})

    @pytest.mark.parametrize("bad", ["#FFF", "红色"])
    def test_底框颜色写错也要报错(self, bad):
        with pytest.raises(ValueError, match="底框颜色"):
            SubtitleStyleSpec.from_dict({"box_color": bad})


class TestStyleFromTimeline:
    def test_有工程样式就用它(self):
        timeline = timeline_with({"size_pct": 6.0, "font": "OPPO Sans H"})

        spec = style_from_timeline(timeline)

        assert spec.size_pct == 6.0
        assert spec.font == "OPPO Sans H"

    def test_没有工程样式给默认(self):
        assert style_from_timeline(timeline_with(None)) == SubtitleStyleSpec()

    def test_写坏了也给默认_不炸(self):
        timeline = timeline_with({"size_pct": 999})

        assert style_from_timeline(timeline) == SubtitleStyleSpec()


class TestStyleForRender:
    def test_没有工程样式原样用全局模板(self):
        fallback = StyleTemplate().to_style()

        style, warning = style_for_render(timeline_with(None), NATIVE_CANVAS, fallback)

        assert style is fallback
        assert warning == ""

    def test_有工程样式时覆盖全局模板(self):
        fallback = SubtitleStyle(font="特黑体", size=84.0)
        timeline = timeline_with({"size_pct": 8.75, "color": "#FF0000"})

        style, warning = style_for_render(timeline, NATIVE_CANVAS, fallback)

        assert warning == ""
        assert style.primary_color == "#FF0000"
        rendered, _, _, _, _, _ = style.scaled_values(NATIVE_CANVAS)
        assert rendered == pytest.approx(188, abs=1)

    def test_写坏了用默认样式并给提醒(self):
        fallback = StyleTemplate().to_style()

        style, warning = style_for_render(timeline_with({"size_pct": 999}),
                                          NATIVE_CANVAS, fallback)

        assert "看不懂" in warning
        rendered, _, _, _, _, _ = style.scaled_values(NATIVE_CANVAS)
        assert rendered == 94

class TestMeasuredCenterSnap:
    def _timeline(self, x, kind):
        spec = SubtitleStyleSpec().to_dict()
        spec["position_x"] = x
        return SimpleNamespace(subtitles={"enabled": True, "lines": [],
                                          "style": spec,
                                          "style_source": {"kind": kind}})

    def test_量出来的位置偏右几个点_渲染时按中心落(self):
        style, warning = style_for_render(self._timeline(0.5333, "measured"),
                                          NATIVE_CANVAS,
                                          StyleTemplate().to_style())

        assert not warning
        assert style.x == 0.5 * 1080

    def test_手动调过的位置不归中(self):
        style, _ = style_for_render(self._timeline(0.5333, "manual"),
                                    NATIVE_CANVAS,
                                    StyleTemplate().to_style())

        assert style.x == 0.5333 * 1080
