"""剪映草稿单位换算 + 前端样式参数模型。

这套换算是对着**真实配对样本**（草稿 + 对应成片）标出来的，
所以测试重点是：**别让标定值被悄悄改掉，也别让换算方向搞反**。

标定来源：
  10月14日 (2)   导出 1080x1920   稿字号 13.0 → 墨迹高 90.5px
  金刚跪          导出 408x726     稿字号  8.0 → 墨迹高 54.0px

教训（写进测试名里，免得以后又犯）：
  · 字号是**导出画面上的绝对尺寸**，跟画布大小无关 ——
    我一开始按画布高度等比缩放，在 408 高的片子上算出 34px，实测 54px
  · 位置**是**相对坐标，要按画布等比
  · 描边也是视觉尺寸，要按画布等比
"""

import pytest

from server.domain.subtitle.draft_units import (
    Canvas,
    panel_x_of,
    panel_y_of,
    pixel_offset_y_of,
    position_of,
    transform_y_of,
    ui_border_width,
    ui_font_size,
)
from server.domain.subtitle.style_params import SubtitleStyleParams

HD = Canvas(1080, 1920)
SMALL = Canvas(408, 726)


class TestPosition:
    def test_配对样本实测值(self):
        """草稿 transform_y -0.4391、导出高 1920 → 第 1381.5 行（成片实测）。"""
        _x, y = position_of(0.0, -0.4391, HD)
        assert y == 1382          # 1381.5 四舍五入

    def test_水平居中(self):
        x, _y = position_of(0.0, 0.0, HD)
        assert x == 540

    def test_位置是相对坐标_按画布等比(self):
        """跟字号不同：位置**要**按画布缩放。"""
        _x_small, y_small = position_of(0.0, -0.4391, SMALL)
        _x_hd, y_hd = position_of(0.0, -0.4391, HD)
        assert y_small / SMALL.height == pytest.approx(y_hd / HD.height, abs=0.01)

    def test_正负方向(self):
        """+1 在上、-1 在下（剪映的 Y 轴向上为正）。"""
        _x, top = position_of(0.0, 1.0, HD)
        _x, bottom = position_of(0.0, -1.0, HD)
        assert top == 0
        assert bottom == HD.height


class TestPanelPosition:
    """面板 Y 的换算。

    真值来自用户截图：草稿 transform_y = -0.4390625，剪映面板显示 Y = -843，
    成片里字幕中心实测在第 1381.5 行（导出 1080x1920）。
    三个数必须互相自洽，否则前端显示的数就跟剪映对不上。
    """

    def test_草稿值换算成面板值(self):
        """-0.4390625 × 1920 = -843 —— 跟用户截图完全一致。"""
        assert panel_y_of(-0.4390625, HD) == -843

    def test_面板值反推草稿值(self):
        assert transform_y_of(-843, HD) == pytest.approx(-0.4390625)

    def test_往返换算无损(self):
        for panel in (-960, -843, 0, 421, 960):
            assert panel_y_of(transform_y_of(panel, HD), HD) == panel

    def test_半画布高对应半点五(self):
        """transform_y 的单位是"半个画布高"，所以 ±0.5 对应面板 ±960。

        注意这不代表 ±0.5 是取值上限：实测用户挪到面板 Y=-1000
        （transform_y -0.5208）也是合法的，文字块允许移出画面。
        """
        assert panel_y_of(-0.5, HD) == -960
        assert panel_y_of(0.5, HD) == 960

    def test_像素偏移量向下为正(self):
        """最直观的量：字幕往下移了多少像素。实测 421.5。"""
        assert pixel_offset_y_of(-0.4390625, HD) == pytest.approx(421.5, abs=0.1)
        assert pixel_offset_y_of(0.0, HD) == 0.0

    def test_三个数指向同一个位置(self):
        """transform_y、面板 Y、像素中心必须互相自洽（真值来自成片实测）。"""
        ty = -0.4390625
        assert panel_y_of(ty, HD) == -843
        center = HD.height / 2 + pixel_offset_y_of(ty, HD)
        assert center == pytest.approx(1381.5, abs=0.1)
        _x, y = position_of(0.0, ty, HD)
        assert y == round(center)

    def test_面板值随导出分辨率变(self):
        """归一化值不变，但面板数字随画布变 —— 所以配置里存归一化值。"""
        assert panel_y_of(-0.4390625, HD) == -843
        assert panel_y_of(-0.4390625, Canvas(720, 1280)) == -562

    def test_横向换算按画布宽(self):
        """transform_x 的单位是半个画布**宽**，所以基准是宽不是高。"""
        assert panel_x_of(0.5, HD) == 540

    def test_画布为零要报错(self):
        with pytest.raises(ValueError, match="不能是 0"):
            transform_y_of(-843, Canvas(1080, 0))


class TestStyleParams:
    def test_默认值来自配对样本(self):
        params = SubtitleStyleParams()
        assert params.font_size == 13.0
        assert params.border_width == 40.0
        assert params.transform_y == pytest.approx(-0.4391)

    def test_换算到渲染值(self):
        """默认值来自配对样本 (2)：字号 13 × 缩放 1.2 = 有效字号 15.6 → 90.5。"""
        got = SubtitleStyleParams().scaled_for(HD)
        assert got["effective_font_size"] == pytest.approx(15.6)
        assert got["ink_height"] == pytest.approx(90.5)
        assert (got["x"], got["y"]) == (540, 1382)
        # 描边：实测约 10px（面板 40、有效字号 15.6），允许 ±3px
        assert got["outline"] == pytest.approx(10.0, abs=3.0)

    def test_描边粗细能调(self):
        """前端改 border_width 要能改到渲染值上，且面板 0 = 无描边。"""
        none = SubtitleStyleParams(border_width=0.0).scaled_for(HD)["outline"]
        thin = SubtitleStyleParams(border_width=20.0).scaled_for(HD)["outline"]
        thick = SubtitleStyleParams(border_width=100.0).scaled_for(HD)["outline"]
        assert none == 0.0
        assert thick > thin > none

    def test_改字号会跟着变(self):
        big = SubtitleStyleParams(font_size=26.0).scaled_for(HD)
        small = SubtitleStyleParams(font_size=13.0).scaled_for(HD)
        assert big["ink_height"] > small["ink_height"]

    def test_缩放会一起影响字号和描边(self):
        """剪映的字号和缩放要合起来看（用户实测：18×1.2 ≈ 21×1.0）。"""
        a = SubtitleStyleParams(font_size=18.0, clip_scale=1.2).scaled_for(HD)
        b = SubtitleStyleParams(font_size=21.0, clip_scale=1.0).scaled_for(HD)
        assert a["ink_height"] == pytest.approx(b["ink_height"], abs=1.0)

    def test_前端能直接拿到面板值(self):
        """前端要显示/编辑面板上那个 Y，就调这个方法。"""
        assert SubtitleStyleParams().panel_position(HD) == (0, -843)

    def test_参数校验挡住不合理的值(self):
        for bad in ({"font_size": 0}, {"font_size": 200},
                    {"border_width": -1}, {"border_width": 500},
                    {"text_color": "白色"}, {"border_color": "#GG0000"},
                    {"transform_x": 2.0}, {"transform_y": -3.0}):
            with pytest.raises(ValueError):
                SubtitleStyleParams(**bad).validate()

    def test_合法值不报错(self):
        SubtitleStyleParams().validate()

    def test_往返字典稳定(self):
        params = SubtitleStyleParams()
        assert SubtitleStyleParams.from_dict(params.to_dict()) == params

    def test_不认识的字段要报错(self):
        """写错字段名不能静默忽略 —— 那样前端以为改了其实没生效。"""
        with pytest.raises(ValueError, match="fontsize"):
            SubtitleStyleParams.from_dict({"fontsize": 13})

    def test_取值范围常量给前端用(self):
        from server.domain.subtitle.style_params import (
            BORDER_WIDTH_RANGE,
            FONT_SIZE_RANGE,
        )
        assert FONT_SIZE_RANGE == (1, 100)
        assert BORDER_WIDTH_RANGE == (0, 100)
