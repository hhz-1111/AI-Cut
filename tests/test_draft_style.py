"""草稿参数 → 渲染样式的换算。

重点守两件事：
  1. **画布口径**：草稿值是在导出画布上量的，SubtitleStyle 要的是
     基准画布（1920）口径 —— 少乘或多乘一次 factor 都会静默出错
  2. **字间距有双重口径**：剪映面板值 vs ASS 像素值，别混

真实样本（草稿 10月14日 (3) + 白底成片）：
  字号 18、transform (-0.0852, -0.5208)、描边面板 70、字间距 0.3
  成片实测：墨迹高 147、字幕中心 (494.5, 1459)、字符空隙 10px
"""

import pytest

from server.domain.subtitle.draft_style import (
    params_from_draft,
    style_from_draft,
)
from server.domain.subtitle.draft_units import Canvas
from server.domain.subtitle.fonts import match_from_jianying
from server.domain.subtitle.style_params import SubtitleStyleParams

HD = Canvas(1080, 1920)


def _draft_sample_params() -> SubtitleStyleParams:
    """白底样本那套参数（除了字间距，其他都来自草稿实测）。"""
    return SubtitleStyleParams(
        font="特黑体",
        font_size=18.0,
        text_color="#FFDE00",
        border_color="#000000",
        border_width=70.0,
        transform_x=-0.08518518518518518,
        transform_y=-0.5208333333333334,
        letter_spacing=0.3,
        clip_scale=1.2,
    )


class TestStyleFromDraft:
    def test_白底样本的位置对上成片(self):
        """成片实测字幕中心 (494.5, 1459)。"""
        style = style_from_draft(_draft_sample_params(), HD)
        assert style.x == pytest.approx(494, abs=1)
        assert style.y == pytest.approx(1459, abs=1)

    def test_白底样本的墨迹高对上成片(self):
        """成片实测墨迹高 147 —— size 是基准画布口径，导出画布就是基准。"""
        style = style_from_draft(_draft_sample_params(), HD)
        assert style.size == pytest.approx(147.0, abs=0.5)

    def test_颜色原样带过去(self):
        style = style_from_draft(_draft_sample_params(), HD)
        assert style.primary_color == "#FFDE00"
        assert style.outline_color == "#000000"

    def test_字间距用基准画布的ASS像素_不是剪映值(self):
        """剪映 0.3 → ASS 像素 14.1（成片实测空隙 10px 对应 Spacing≈14）。

        守这个是因为 `SubtitleStyle.letter_spacing` 和
        `SubtitleStyleParams.letter_spacing` 同名但不同刻度，
        传错了会静默变成"几乎是 0"。
        """
        style = style_from_draft(_draft_sample_params(), HD)
        assert style.letter_spacing == pytest.approx(14.1, abs=0.2)
        # 渲染时 scaled_values 会再乘画布 factor，1080p（=基准）不该再变
        assert style.scaled_values((1080, 1920))[3] == pytest.approx(14.1, abs=0.2)

    def test_换小画布时字间距等比缩小(self):
        style = style_from_draft(_draft_sample_params(), HD)
        small = style.scaled_values((720, 1280))[3]
        assert small == pytest.approx(14.1 * 1280 / 1920, abs=0.2)


class TestFontMatching:
    def test_剪映字体名能对上我们的字体(self):
        """草稿里存的是 `特黑体-思源黑体1号`，要能认出来。"""
        assert match_from_jianying("特黑体-思源黑体1号") == "Source Han Sans CN Heavy"

    def test_认不出来的字体给None(self):
        """认不出来要返回 None 让调用方提示，不能假装认出来了。"""
        assert match_from_jianying("励字行楷简繁") is None

    def test_多个命中时取最长的(self):
        """`思源黑体 Bold` 不能输给 `思源黑体`。"""
        got = match_from_jianying("思源黑体 Bold 加粗版")
        assert got == "Source Han Sans CN Bold"


class TestParamsFromDraft:
    def test_从草稿样式建参数(self):
        from server.infra.jianying.draft_reader import SubtitleStyle as DraftStyle

        draft = DraftStyle(
            font_size=18.0, transform_x=-0.0852, transform_y=-0.5208,
            scale=1.2, text_color="#FFDE00", border_color="#000000",
            border_width=0.14, shadow_distance=5.0, shadow_color="#000000",
            shadow_alpha=0.9, letter_spacing=0.3,
            font_name="特黑体-思源黑体1号", font_path="C:/x.otf",
            canvas=(1080, 1920), line_count=39,
        )
        params = params_from_draft(draft, font_label="特黑体")
        params.validate()
        assert params.font_size == 18.0
        assert params.letter_spacing == 0.3
        # 归一化 0.14 → 面板 70
        assert params.border_width == pytest.approx(70.0, abs=0.01)
        # 阴影 alpha 0.9 → 百分比 90
        assert params.shadow_alpha == pytest.approx(90.0)
        assert params.clip_scale == 1.2
