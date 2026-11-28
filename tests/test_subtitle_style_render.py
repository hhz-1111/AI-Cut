"""工程级字幕样式在渲染链路里的生效方式。

盯四件事：
  1. 时间轴 `subtitles.style` 存了就要真的改变 ASS（预览/渲染同源的前提）
  2. 没存时画面必须跟以前一模一样（老工程不能因为这次升级变样）
  3. 存坏了不能把出片搞挂，但要提醒（不能悄悄当没看见）
  4. 底框（圆角矩形）是 Layer 0 的矢量绘制，必须垫在文字（Layer 1）下面
"""

import pytest

from golden.timeline_fixture import convert as _convert
from golden.timeline_fixture import timeline as _timeline
from server.domain.subtitle import box_metrics, text_width_px


def subtitle_text(tmp_path) -> str:
    return (tmp_path / "subtitle.ass").read_text(encoding="utf-8")


def ass_lines(tmp_path) -> list[str]:
    return subtitle_text(tmp_path).splitlines()


def style_fields(tmp_path) -> list[str]:
    """ASS 的 Style 行按逗号切开。字段顺序见 ass_writer.STYLE_FORMAT。"""
    line = [row for row in ass_lines(tmp_path) if row.startswith("Style:")][0]
    return line.split(",")


def dialogue_lines(tmp_path) -> list[str]:
    return [row for row in ass_lines(tmp_path) if row.startswith("Dialogue:")]


def text_dialogue(tmp_path) -> str:
    """文字那条 Dialogue（Layer 1）。底框是 Layer 0，排在它前面。"""
    return [row for row in dialogue_lines(tmp_path)
            if row.startswith("Dialogue: 1,")][0]


def box_dialogue(tmp_path) -> str | None:
    """底框那条 Dialogue（Layer 0）；不开底框时没有。"""
    boxes = [row for row in dialogue_lines(tmp_path)
             if row.startswith("Dialogue: 0,")]
    return boxes[0] if boxes else None


def box_path(tmp_path) -> str:
    """底框 Dialogue 里 {标签} 之后的矢量路径。"""
    return box_dialogue(tmp_path).split("}", 1)[1]


def subtitles_with(style: dict | None) -> dict:
    # 行落在夹具默认空镜区间 [100,160) 里：普通工程只烧空镜区间内的字幕，
    # 这里的用例只关心 ASS 怎么长，不关心可见性（可见性看 test_subtitle_visibility）。
    data = {"enabled": True,
            "lines": [{"id": "sub_001", "start_frame": 100, "end_frame": 160,
                       "text": "今天这个价格"}]}
    if style is not None:
        data["style"] = style
    return data


def custom_style() -> dict:
    """一套跟默认明显不同的样式，好确认每一项都真生效了。"""
    return {
        "font": "OPPO Sans H",
        "size_pct": 8.75,
        "bold": False,
        "color": "#FF0000",
        "outline_color": "#0000FF",
        "outline_pct": 0.8594,
        "shadow_pct": 0.5,
        "position_x": 0.25,
        "position_y": 0.5,
        "width_scale": 1.2,
        "letter_spacing_pct": 0.2,
        "box_enabled": True,
        "box_color": "#101010",
        "box_alpha": 200,
        "box_radius_pct": 30,
    }


class TestProjectStyleRenders:
    def test_字号字体颜色位置都按工程样式走(self, tmp_path):
        project = _timeline(subtitles=subtitles_with(custom_style()))

        result = _convert(project, tmp_path=tmp_path)

        assert result.warnings == []
        fields = style_fields(tmp_path)
        assert fields[1] == "OPPOSans H"          # 字体内部名
        # 字号按字体标定：8.75% × 1280 = 112px 墨迹高；OPPO Sans H 的
        # 「墨迹高/Fontsize」系数比思源黑体高 17%（0.6973 / 0.5957），
        # 所以 Fontsize 是 161 而不是旧的 188（旧值全字体都按特黑体锚点算）。
        from server.domain.subtitle.fonts import ink_ratio_of
        assert fields[2] == str(round(112 / ink_ratio_of("OPPO Sans H")))
        assert fields[3] == "&H000000FF"          # 红（BGR 写法）
        assert fields[5] == "&H00FF0000"          # 蓝描边（BGR 写法）
        assert fields[7] == "0"                   # bold=False
        assert fields[11] == "120"                # width_scale 1.2
        assert float(fields[13]) == pytest.approx(2.56)   # 字距 0.2% 高度
        assert fields[15] == "1"                  # BorderStyle=1，底框不再交给 libass
        assert fields[16] == "11.0"               # 描边 0.8594% 高度
        assert float(fields[17]) == pytest.approx(9.6)     # 阴影 0.5% 高度

    def test_底框改成Layer0的矢量圆角矩形(self, tmp_path):
        project = _timeline(subtitles=subtitles_with(custom_style()))

        _convert(project, tmp_path=tmp_path)

        box = box_dialogue(tmp_path)
        assert box is not None
        assert box.startswith("Dialogue: 0,")
        assert r"\p1" in box                      # 矢量绘制
        assert r"\bord0" in box                   # 不然会继承文字描边多一圈
        assert r"\fscx100" in box                 # 不然会被 Style 的 ScaleX 拉宽
        assert r"\1c&H101010&" in box             # 底框色（BGR）
        assert r"\1a&HC8&" in box                 # 透明度 200（00=不透明）
        # 字号 8.75% → 720p 墨迹高 112px；圆角 30% ≈ 33.6px
        assert box_path(tmp_path).startswith("m 33.6 0 l ")

    def test_底框图层必须排在文字下面(self, tmp_path):
        project = _timeline(subtitles=subtitles_with(custom_style()))

        _convert(project, tmp_path=tmp_path)

        rows = ass_lines(tmp_path)
        box = next(i for i, row in enumerate(rows) if row.startswith("Dialogue: 0,"))
        text = next(i for i, row in enumerate(rows) if row.startswith("Dialogue: 1,"))
        assert box < text

    def test_位置按相对坐标落到画面上(self, tmp_path):
        project = _timeline(subtitles=subtitles_with(custom_style()))

        _convert(project, tmp_path=tmp_path)

        # 720p 画布：x=0.25*1080*2/3=180，y=0.5*1920*2/3=640
        assert r"{\pos(180,640)\an5}" in text_dialogue(tmp_path)
        assert r"\pos(180,640)\an5" in box_dialogue(tmp_path)

    def test_改字体不影响逐行颜色覆盖(self, tmp_path):
        subtitles = subtitles_with({"color": "#FF0000"})
        subtitles["lines"][0]["color"] = "#F8DF11"
        project = _timeline(subtitles=subtitles)

        _convert(project, tmp_path=tmp_path)

        assert r"\c&H0011DFF8" in text_dialogue(tmp_path)


class TestBoxCorner:
    def _box_path_for(self, tmp_path, **overrides) -> str:
        style = {**custom_style(), **overrides}
        project = _timeline(subtitles=subtitles_with(style))
        _convert(project, tmp_path=tmp_path)
        return box_path(tmp_path)

    def test_半径0是直角_半径50是圆角(self, tmp_path):
        square = self._box_path_for(tmp_path, box_radius_pct=0)
        round_ = self._box_path_for(tmp_path, box_radius_pct=50)

        assert " b " not in square               # 直角矩形没有贝塞尔
        assert " b " in round_                   # 圆角靠四段贝塞尔
        assert square != round_

    def test_不填圆角默认18(self, tmp_path):
        project = _timeline(subtitles=subtitles_with({"box_enabled": True}))

        _convert(project, tmp_path=tmp_path)

        # 默认 size 4.375% → 720p 墨迹高 56；18% ≈ 10.1px
        assert box_path(tmp_path).startswith("m 10.1 0")

    def test_不开底框就不生成矩形(self, tmp_path):
        project = _timeline(subtitles=subtitles_with(
            {**custom_style(), "box_enabled": False}))

        _convert(project, tmp_path=tmp_path)

        assert box_dialogue(tmp_path) is None
        assert r"\p1" not in subtitle_text(tmp_path)
        assert len(dialogue_lines(tmp_path)) == 1


class TestTextWidth:
    """底框宽度估算：宁可宽 5%，也不能窄到字贴边。"""

    def test_汉字比半角字母宽(self):
        assert text_width_px("国国", 56) > text_width_px("ab", 56)

    def test_换行只按最长一行算(self):
        assert text_width_px("短\\N很长的一行", 56) == text_width_px("很长的一行", 56)

    def test_底框高度和左右内边距(self):
        box = box_metrics("今天", 56)

        assert box.height == pytest.approx(1.5 * 56)
        assert box.width == pytest.approx(text_width_px("今天", 56) + 2 * 0.3 * 56)
        assert box.radius == 0

    def test_横向加宽和字距都算进宽度(self):
        box = box_metrics("今天", 56, scale_x=1.2, letter_spacing=10, radius=5)

        assert box.width == pytest.approx(
            text_width_px("今天", 56) * 1.2 + 10 + 2 * 0.3 * 56)
        assert box.radius == 5


class TestFallback:
    def test_没有工程样式还是老默认画面(self, tmp_path):
        """这是升级的底线：老工程出片必须一个数都不变。"""
        project = _timeline(subtitles=subtitles_with(None))

        result = _convert(project, tmp_path=tmp_path)

        assert result.warnings == []
        fields = style_fields(tmp_path)
        assert fields[1] == "Source Han Sans CN Heavy"
        assert fields[2] == "94"
        assert r"\pos(366,901)\an5" in text_dialogue(tmp_path)
        assert box_dialogue(tmp_path) is None     # 默认不开底框，不生成矩形

    def test_写坏的样式不炸_用默认并提醒(self, tmp_path):
        project = _timeline(subtitles=subtitles_with({"size_pct": 999}))

        result = _convert(project, tmp_path=tmp_path)

        assert (tmp_path / "subtitle.ass").is_file()
        assert [w.code for w in result.warnings] == ["SUBTITLE_STYLE_INVALID"]
        assert "字幕样式" in result.warnings[0].message
        assert style_fields(tmp_path)[2] == "94"


class TestRules:
    def test_新的工程样式不会被当成样式丢失(self, tmp_path):
        project = _timeline(subtitles=subtitles_with(custom_style()))

        result = _convert(project, tmp_path=tmp_path)

        assert all(w.code != "SUBTITLE_STYLE_IGNORED" for w in result.warnings)

    def test_旧的_style_override_提醒保持原样(self, tmp_path):
        """老前端可能还在写 style_override，这条提醒不能顺手删掉。"""
        subtitles = subtitles_with(None)
        subtitles["style_override"] = {"x": 1}
        project = _timeline(subtitles=subtitles)

        result = _convert(project, tmp_path=tmp_path)

        assert "SUBTITLE_STYLE_IGNORED" in [w.code for w in result.warnings]
