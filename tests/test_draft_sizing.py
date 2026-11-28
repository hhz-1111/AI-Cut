"""字号 / 描边 / 字间距的标定（对应 draft_sizing.py）。

这套标定是对着**真实配对样本**（草稿 + 对应成片）标出来的，
所以测试重点是：**别让标定值被悄悄改掉**，以及"超出标定范围别算出离谱值"。

标定来源（三个成片样本，都 1080×1920 白底黄字黑边）：

    样本          字号  缩放  有效字号  墨迹高  描边  面板
    (2)           13    1.2   15.6      90.5    ~10   40
    (3)改改        18    1.2   21.6     147.0    ~15   70
    (3)改改改      21    1.0   21.0     147.0    ~15   70

教训（写进测试名里，免得以后又犯）：
  · **字号要乘 clip.scale**（有效字号）才对得齐 —— 只用字号找了很久
  · 字号 → 墨迹高**不是直线**（直线外推会偏十几像素）
  · 二次曲线**出了标定范围会乱飞**（曾算出 -23.8 的负数）
"""

import pytest

from server.domain.subtitle.draft_sizing import (
    CALIBRATION_POINTS,
    border_outline_value,
    ink_height_of,
    letter_spacing_value,
)
from server.domain.subtitle.draft_units import Canvas
from server.domain.subtitle.style_params import SubtitleStyleParams

HD = Canvas(1080, 1920)
SMALL = Canvas(408, 726)


class TestInkCurve:
    def test_标定点回代零误差(self):
        """曲线必须精确复现标定点 —— 这是标定的意义。"""
        for effective, ink in CALIBRATION_POINTS:
            assert ink_height_of(effective) == pytest.approx(ink, abs=0.05)

    def test_有效字号是字号乘缩放(self):
        """三个样本要用"字号 × clip.scale"才对得齐。

        这是踩了很久的坑：只用字号的话三份样本怎么都对不上；
        乘上缩放立刻自洽（18×1.2 ≈ 21×1.0，用户就是想让视觉大小不变）。
        """
        by_plain = SubtitleStyleParams(font_size=13.0, clip_scale=1.2)
        assert by_plain.scaled_for(HD)["effective_font_size"] == pytest.approx(15.6)

    def test_有效字号跟画布无关(self):
        """有效字号是导出画面上的绝对尺寸，换画布不该变。"""
        assert ink_height_of(21.0) == pytest.approx(ink_height_of(21.0, HD))
        assert ink_height_of(21.0) == pytest.approx(ink_height_of(21.0, SMALL))

    def test_曲线是单调递增的(self):
        assert ink_height_of(22.0) > ink_height_of(18.0) > ink_height_of(10.0)

    def test_不是直线(self):
        """曲线不是直线：用两端点直线外推，会明显偏离插值结果。

        为什么这个区分重要：三个标定点如果当直线处理，跨度一大就偏十几像素。
        实测确实如此 —— 我一度用直线算出 127 而实测 147。
        """
        points = sorted(CALIBRATION_POINTS)
        (x0, y0), (x1, y1) = points[0], points[-1]
        slope = (y1 - y0) / (x1 - x0)
        probe = 27.0                    # 超出标定范围一点
        line = y0 + slope * (probe - x0)
        assert abs(line - ink_height_of(probe)) > 5

    def test_标定范围内单调(self):
        values = [ink_height_of(x) for x in (15.6, 17.0, 19.0, 21.0, 21.6)]
        assert values == sorted(values)

    def test_超出范围不出现负数(self):
        """实测过的坑：字号 26 × 缩放 1.2（有效字号 31.2）曾算出 -23.8。

        二次曲线往外推会乱飞，所以范围外要单独处理。
        """
        for effective in (5.0, 10.0, 31.2, 40.0, 100.0):
            assert ink_height_of(effective) >= 0.0

    def test_全范围单调(self):
        """前端能把字号滑到任何值，所以全程不能出现回退。"""
        values = [ink_height_of(x) for x in range(5, 41)]
        assert values == sorted(values)


class TestBorder:
    """描边换算。

    用户对这项的要求是"能调粗细，接受正常误差"（约 ±3px）。
    """

    def test_面板40的描边接近实测(self):
        """有效字号 15.6、面板 40 → 实测约 10px。"""
        got = border_outline_value(40.0, 15.6, HD)
        assert got == pytest.approx(10.0, abs=3.0)

    def test_面板70的描边接近实测(self):
        got = border_outline_value(70.0, 21.6, HD)
        assert got == pytest.approx(15.0, abs=5.0)

    def test_面板值越大描边越粗(self):
        """这是用户唯一的需求：能调粗细，且方向对。"""
        values = [border_outline_value(v, 21.0, HD) for v in (0, 20, 50, 80, 100)]
        assert values == sorted(values)

    def test_面板0就是没描边(self):
        """面板粗细为 0 时不该有边。带截距的拟合会在这里出错（算出十几像素）。"""
        assert border_outline_value(0.0, 21.0, HD) == 0.0

    def test_字号越大描边越粗(self):
        """描边是相对字号的比例，所以字号变大描边也该变粗。"""
        small = border_outline_value(70.0, 15.0, HD)
        large = border_outline_value(70.0, 21.0, HD)
        assert large > small

    def test_描边按画布等比(self):
        """描边是视觉尺寸，跟着画面走（跟字号不一样）。"""
        assert border_outline_value(40.0, 21.0, SMALL) == pytest.approx(
            border_outline_value(40.0, 21.0, HD) * SMALL.height / HD.height,
            abs=0.05)


class TestLetterSpacing:
    def test_标定值跟实测对得上(self):
        """0.3 → 14.1，实测约 14。"""
        assert letter_spacing_value(0.3, HD) == pytest.approx(14.1, abs=0.2)

    def test_零就是零(self):
        assert letter_spacing_value(0.0, HD) == 0.0

    def test_按画布高度缩放(self):
        assert letter_spacing_value(0.3, SMALL) == pytest.approx(
            14.1 * SMALL.height / HD.height, abs=0.2)
