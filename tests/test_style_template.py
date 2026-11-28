"""字幕样式模板：字号/位置/颜色/描边这四项的口径换算。

这套换算我手推错过四次（在 720 / 1920 / 1280 三个数之间绕），
所以这里**用不变量钉住**，而不是照着公式再推一遍：

    模板里写多少字号，渲到那个原生画布上就必须是多少字号。

另外守住：配置文件里的像素值是"原生画布口径"（跟量测脚本读出来的
长得一样），换画布时的缩放由模板负责，别让调用方自己乘。
"""

import json
from pathlib import Path

import pytest

from server.domain.subtitle import (
    NATIVE_CANVAS_HEIGHT,
    REFERENCE_HEIGHT,
    StyleTemplate,
    load_template,
)

NATIVE_CANVAS = (720, 1280)


class TestClosingTheLoop:
    """模板字号 → 渲染字号，必须原样回来。"""

    @pytest.mark.parametrize("font_size", [60, 80, 94, 110, 130])
    def test_字号来回闭合(self, font_size):
        style = StyleTemplate(font_size=font_size).to_style()
        rendered, _, _, _, _, _ = style.scaled_values(NATIVE_CANVAS)
        assert rendered == pytest.approx(font_size, abs=0.6)

    def test_默认模板就是实测那套(self):
        style = StyleTemplate().to_style()
        rendered, outline, scale_x, _, x, y = style.scaled_values(NATIVE_CANVAS)
        assert rendered == 94
        assert outline == pytest.approx(5.5)
        assert scale_x == 100
        assert (x, y) == (366, 901)

    def test_模板和默认值必须出同一个字号(self):
        """字幕样式有两条入口，两条都得在 720p 出 94。

        `SubtitleStyle()`（代码默认值）和 `StyleTemplate()`（配置模板）
        是两个独立的换算实现。改一处漏另一处，出片字号就会悄悄变 ——
        我在这里踩过：两条路各出 94 和 99。所以专门盯这一条。
        """
        from server.domain.subtitle import SubtitleStyle

        by_template, _, _, _, _, _ = StyleTemplate().to_style().scaled_values(NATIVE_CANVAS)
        by_default, _, _, _, _, _ = SubtitleStyle().scaled_values(NATIVE_CANVAS)
        assert by_template == by_default == 94

        # 1080p 也要同步（不能只在 720p 对得上）
        big_template, _, _, _, _, _ = StyleTemplate().to_style().scaled_values((1080, 1920))
        big_default, _, _, _, _, _ = SubtitleStyle().scaled_values((1080, 1920))
        assert big_template == big_default == 141

    def test_换到1080p效果等价(self):
        """720p 和 1080p 用同一份模板，出来的画面必须一样。"""
        style = StyleTemplate().to_style()
        small = style.scaled_values(NATIVE_CANVAS)
        large = style.scaled_values((1080, 1920))
        # 字号按画布高度等比放大 1.5 倍
        assert large[0] == pytest.approx(small[0] * 1.5, abs=1)
        # 描边同理
        assert large[1] == pytest.approx(small[1] * 1.5, abs=0.1)
        # 位置按比例落，换算回百分比应当一致
        assert large[4] / 1080 == pytest.approx(small[4] / 720, abs=0.01)
        assert large[5] / 1920 == pytest.approx(small[5] / 1280, abs=0.01)


class TestTemplateValues:
    def test_位置换算到基准画布(self):
        style = StyleTemplate(x=366, y=901).to_style()
        factor = REFERENCE_HEIGHT / NATIVE_CANVAS_HEIGHT
        assert style.x == pytest.approx(366 * factor)
        assert style.y == pytest.approx(901 * factor)

    def test_描边换算到基准画布(self):
        style = StyleTemplate(outline_width=5.5).to_style()
        factor = REFERENCE_HEIGHT / NATIVE_CANVAS_HEIGHT
        assert style.outline_width == pytest.approx(5.5 * factor)

    def test_颜色原样传过去(self):
        style = StyleTemplate(primary_color="#F8DF11",
                              outline_color="#101010").to_style()
        assert style.primary_color == "#F8DF11"
        assert style.outline_color == "#101010"

    def test_横向缩放原样传(self):
        style = StyleTemplate(width_scale=1.13).to_style()
        _, _, scale_x, _, _, _ = style.scaled_values(NATIVE_CANVAS)
        assert scale_x == 113


class TestLoadTemplate:
    def test_没有文件就用默认值(self, tmp_path):
        template = load_template(tmp_path / "不存在.json")
        assert template.font_size == 94.0

    def test_none也给默认值(self):
        assert load_template(None).font_size == 94.0

    def test_读文件(self, tmp_path):
        path = tmp_path / "style.json"
        path.write_text(json.dumps({"font_size": 110, "y": 1000}),
                        encoding="utf-8")
        template = load_template(path)
        assert template.font_size == 110
        assert template.y == 1000
        # 没写的字段保持默认
        assert template.primary_color == "#FFFFFF"

    def test_往返稳定(self, tmp_path):
        path = tmp_path / "style.json"
        path.write_text(json.dumps(StyleTemplate().to_dict(), ensure_ascii=False),
                        encoding="utf-8")
        assert load_template(path) == StyleTemplate()

    def test_不认识的字段要报错(self, tmp_path):
        """写错字段名不能静默忽略 —— 那样用户以为改了其实没生效。"""
        path = tmp_path / "style.json"
        path.write_text(json.dumps({"fontsize": 94}), encoding="utf-8")
        with pytest.raises(ValueError, match="fontsize"):
            load_template(path)

    def test_坏JSON要说人话(self, tmp_path):
        path = tmp_path / "style.json"
        path.write_text("{不是 JSON", encoding="utf-8")
        with pytest.raises(ValueError, match="读不出来"):
            load_template(path)

    def test_最外层不是对象要报错(self, tmp_path):
        path = tmp_path / "style.json"
        path.write_text("[1, 2]", encoding="utf-8")
        with pytest.raises(ValueError, match="对象"):
            load_template(path)

    def test_样板文件能被读出来(self):
        """config/style.example.json 是给用户抄的，必须合法。"""
        example = Path(__file__).resolve().parents[1] / "config" / "style.example.json"
        if not example.is_file():
            pytest.skip("没有样板文件")
        template = load_template(example)
        assert template.font_size > 0
        assert template.primary_color.startswith("#")
