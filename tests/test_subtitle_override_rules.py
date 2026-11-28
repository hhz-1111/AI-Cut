"""逐行样式覆盖的生效规则 + 花字行距字距 + 量测不覆盖手调（审计 P1-2/P1-3/P1-5/P2-9）。

盯四件事：
  1. 面板上每个"仅这一行"的字段都真的进 ASS（以前字体/粗体/描边/阴影/底框/行距被吞）；
  2. `style_source=manual` 工程里，手调字段生效、量测字段不生效，预览和出片同一套规则；
  3. 花字"行距"按画布缩放、"字距"和普通字幕同一个像素口径；
  4. "重新量样式"不再覆盖用户手调过的行。
"""

from fractions import Fraction

import pytest

from server.domain.render.huazi_layout import _spacing_of, huazi_placements
from server.domain.render.subtitle_track import _override_style, subtitle_lines_of
from server.domain.subtitle import (
    HuaziLayer,
    HuaziStyle,
    SubtitleLine,
    SubtitleStyle,
    build,
)
from server.domain.timeline.models import Timeline

FPS = Fraction(30, 1)
CANVAS = (720, 1280)
BASE = SubtitleStyle(font="思源黑体", x=360, y=900)


def ass_rows(line, style=None) -> list[str]:
    content = build([line], style or BASE, CANVAS, FPS).content
    return [row for row in content.splitlines() if row.startswith("Dialogue:")]


def text_row(line, style=None) -> str:
    return [row for row in ass_rows(line, style)
            if row.startswith("Dialogue: 1,")][0]


def timeline(style_override: dict, kind: str = "manual") -> Timeline:
    return Timeline.from_dict({
        "project_id": "p", "fps": "30", "duration_frames": 120,
        "canvas": {"w": 720, "h": 1280},
        "base": {"asset_id": "a"},
        "brolls": [],
        "subtitles": {
            "enabled": True,
            "style": {"size_pct": 4.5, "color": "#FFFFFF"},
            "style_source": {"kind": kind},
            "lines": [{"start_frame": 0, "end_frame": 30, "text": "测试字幕",
                       "style_override": style_override}],
        },
    })


class TestLineOverrideFields:
    """P1-2：面板上"仅这一行"的每个字段都要在 ASS 里看到对应标签。"""

    @pytest.mark.parametrize("extra, expected", [
        ({"font": "OPPO Sans H"}, "\\fnOPPOSans H"),
        ({"bold": False}, "\\b0"),
        ({"outline_pct": 1.0}, "\\bord12.8"),
        ({"shadow_pct": 1.0}, "\\shad19.2"),
        ({"size_pct": 6.0}, "\\fs"),
    ])
    def test_字段改掉之后_ASS_有对应标签(self, extra, expected):
        style = _override_style(BASE, extra, CANVAS)
        row = text_row(SubtitleLine(0, 60, "测试字幕", style=style))

        assert expected in row

    def test_字体和粗体真的按覆盖走(self):
        style = _override_style(BASE, {"font": "OPPO Sans H", "bold": False}, CANVAS)

        assert style.font == "OPPO Sans H"
        assert style.bold is False

    def test_描边阴影按画布像素换算(self):
        style = _override_style(BASE, {"outline_pct": 1.0, "shadow_pct": 0.5}, CANVAS)

        # 覆盖率是"占画面高度的百分比"，SubtitleStyle 内部存基准画布像素
        assert style.outline_width == pytest.approx(19.2)
        assert style.shadow_depth == pytest.approx(9.6)

    def test_底框字段进样式并且画出框(self):
        style = _override_style(BASE, {"box_enabled": True, "box_color": "#101010",
                                       "box_alpha": 200, "box_radius_pct": 30}, CANVAS)
        rows = ass_rows(SubtitleLine(0, 60, "测试字幕", style=style))
        box = [row for row in rows if row.startswith("Dialogue: 0,")][0]

        assert style.opaque_box is True and style.box_alpha == 200
        assert r"\1c&H101010&" in box and r"\1a&HC8&" in box
        assert " b " in box                      # 30% 圆角
        assert box.split("}", 1)[1].startswith("m 16.8 0")   # 30% × 56px 墨迹高

    def test_行距覆盖改变多行排版(self):
        plain = SubtitleStyle(font="思源黑体", x=360, y=900)
        spaced = _override_style(BASE, {"line_spacing_pct": 10}, CANVAS)
        plain_rows = ass_rows(SubtitleLine(0, 60, "上\n下"), plain)
        spaced_rows = ass_rows(SubtitleLine(0, 60, "上\n下", style=spaced))

        import re
        def ys(rows):
            return sorted(int(m.group(1)) for row in rows
                          for m in [re.search(r"\\pos\(\d+,(\d+)\)", row)] if m)
        assert ys(spaced_rows)[1] - ys(spaced_rows)[0] == pytest.approx(
            ys(plain_rows)[1] - ys(plain_rows)[0] + 128, abs=1)

    def test_写坏的值不影响别的字段(self):
        style = _override_style(BASE, {"bold": "是的", "box_alpha": 999,
                                       "font": "OPPO Sans H"}, CANVAS)

        assert style.font == "OPPO Sans H"
        assert style.bold == BASE.bold                 # 非 bool 忽略
        assert style.box_alpha == 255                  # 夹到合法区间


class TestManualRules:
    """P1-3：manual 工程里手调字段生效、量测字段不生效。"""

    def _style_of(self, override, kind="manual"):
        return subtitle_lines_of(timeline(override, kind), canvas=CANVAS)[0].style

    def test_标记过手调的覆盖仍然生效(self):
        style = self._style_of({"size_pct": 6.7, "color": "#FF0000",
                                "_manual": True})

        assert style is not None
        assert style.primary_color == "#FF0000"
        assert style.size == pytest.approx(6.7 / 100 * 1920)

    def test_量测出来的覆盖在_manual_工程里不生效(self):
        assert self._style_of({"size_pct": 6.7, "color": "#FF0000"}) is None

    def test_手调字段清单精确生效(self):
        style = self._style_of({"size_pct": 6.7, "color": "#FF0000",
                                "width_scale": 1.3, "_manual": True,
                                "_manual_fields": ["color"]})

        assert style.primary_color == "#FF0000"
        assert style.size == pytest.approx(4.5 / 100 * 1920)   # 工程样式，不是覆盖
        assert style.width_scale == pytest.approx(BASE.width_scale)

    def test_非_manual_工程两种覆盖都生效(self):
        style = self._style_of({"size_pct": 6.7, "color": "#FF0000",
                                "_manual": True}, kind="measured")

        assert style.primary_color == "#FF0000"
        assert style.size == pytest.approx(6.7 / 100 * 1920)

    def test_出片_ASS_里能看到手调覆盖(self):
        line = subtitle_lines_of(
            timeline({"color": "#FF0000", "_manual": True}), canvas=CANVAS)[0]
        row = text_row(line)

        assert "\\c&H000000FF" in row


class TestHuaziSpacingAndLineSpacing:
    """P1-5：行距按画布缩放；字距和普通字幕同一个像素口径。"""

    def test_行距按画布缩放(self):
        style = SubtitleStyle(line_spacing=192.0)   # 10% × 1920（基准画布）

        # 720p：多出来的行距应该是 128px，不是 192px
        assert style.line_advance_at(CANVAS) == pytest.approx(56 * 1.35 + 128)

    def test_字距和普通字幕同一个像素数(self):
        style = SubtitleStyle(letter_spacing=96.0)   # 5% × 1920

        # 普通字幕的行内 Spacing（画布像素）
        assert style.scaled_values(CANVAS)[3] == pytest.approx(64.0)
        # 花字几何拿到的字距也必须一样
        assert _spacing_of(style, CANVAS, 56.0) == pytest.approx(64.0)

    def _huazi(self) -> HuaziStyle:
        return HuaziStyle(id="blue_red", name="蓝底红字", kind="sdf", font="特黑体",
                          layers=(HuaziLayer(0.0, (0.0, 0.0), "#F8F8FC"),))

    def test_花字条目带的是画布像素字距(self):
        line = SubtitleLine(0, 30, "今天的价格", huazi=self._huazi())
        style = SubtitleStyle(letter_spacing=96.0)

        placement = huazi_placements([line], style, CANVAS)[0]

        assert placement.letter_spacing == pytest.approx(64.0)

    def test_花字行距覆盖让两行花字分开(self):
        style = _override_style(SubtitleStyle(font="特黑体"),
                                {"line_spacing_pct": 10}, CANVAS)
        line = SubtitleLine(0, 30, "上\n下", huazi=self._huazi())

        placements = huazi_placements([line], style, CANVAS)

        assert len(placements) == 2
        assert placements[1].y - placements[0].y == pytest.approx(
            style.line_advance_at(CANVAS), abs=1)


class TestMeasureDoesNotOverwriteManual:
    """P2-9：重新量样式时不能覆盖用户手调过的行。"""

    def test_手调行原样保留(self):
        from server.api.apply_subtitles import _line_with_override

        row = {"id": "a", "text": "x",
               "style_override": {"size_pct": 5, "color": "#FF0000", "_manual": True}}

        merged = _line_with_override(row, {"a": {"size_pct": 4.4, "color": "#FFFF00"}})

        assert merged["style_override"]["size_pct"] == 5
        assert merged["style_override"]["color"] == "#FF0000"

    def test_没手调的行照旧覆盖(self):
        from server.api.apply_subtitles import _line_with_override

        row = {"id": "a", "text": "x", "style_override": {"size_pct": 5}}

        merged = _line_with_override(row, {"a": {"size_pct": 4.4}})

        assert merged["style_override"]["size_pct"] == 4.4
