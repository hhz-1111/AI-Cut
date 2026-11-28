"""纯逻辑：逐行量测样本 → 工程主样式 + 每行完整覆盖。用假样本，不碰 ffmpeg。"""

from server.domain.subtitle.style_probe import ProbeOptions, ProbeResult, probe_style
from server.domain.subtitle.style_spec import SubtitleStyleSpec


def sample(text, start=0, end=15, color="#FFD400", outline="#000000",
           size=4.5, x=0.5, y=0.72, width_scale=1.0, spacing=0.0,
           pure=True) -> dict:
    return {"text": text, "start_frame": start, "end_frame": end,
            "color": color, "outline_color": outline, "size_pct": size,
            "position_x": x, "position_y": y,
            "width_scale": width_scale, "letter_spacing_pct": spacing,
            "confidence": 0.9, "pure": pure}


def main(color="#FFD400", outline="#000000", size=4.5, x=0.5, y=0.72) -> dict:
    return {"color": color, "outline_color": outline, "size_pct": size,
            "position_x": x, "position_y": y}


class TestFontFallback:
    def test_样式量不到也要把认出的字体带出来(self):
        """用户口径：整段口播都是一种字体；样式量不准不能把字体结论一起丢掉。"""
        got = probe_style(
            measurement(sample("第一句", pure=False), font="OPPO Sans H",
                        font_confidence=0.73),
            lines((0, 15, "第一句")))

        assert got.style is None
        assert got.font == "OPPO Sans H"
        assert got.font_confidence == 0.73


def measurement(*rows, confidence=0.85, main_style=None, skipped=None,
                font=None, font_confidence=None) -> dict:
    data = {"canvas": [720, 1280], "width_scale": 1.0,
            "letter_spacing_pct": 0.3, "confidence": confidence,
            "main": main_style or main(),
            "samples": list(rows), "skipped": list(skipped or [])}
    if font is not None:
        data["font"] = font
    if font_confidence is not None:
        data["font_confidence"] = font_confidence
    return data


def lines(*rows) -> list[dict]:
    return [{"id": f"se_{index}", "start_frame": start, "end_frame": end, "text": text}
            for index, (start, end, text) in enumerate(rows, start=1)]


class TestMainStyle:
    def test_主样式来自量测给的主组(self):
        got = probe_style(measurement(sample("第一句", 0, 15),
                                      sample("第二句", 15, 30)),
                          lines((0, 15, "第一句"), (15, 30, "第二句")))

        assert got.style is not None
        assert got.style["color"] == "#FFD400"
        assert got.style["size_pct"] == 4.5
        assert got.style["width_scale"] == 1.0
        assert got.style["letter_spacing_pct"] == 0.0
        assert got.source["kind"] == "measured"
        SubtitleStyleSpec.from_dict(got.style)

    def test_纯色行都写完整覆盖(self):
        got = probe_style(measurement(
            sample("第一句", 0, 15),
            sample("第二句", 15, 30, color="#FFFFFF", size=6.7),
        ), lines((0, 15, "第一句"), (15, 30, "第二句")))

        assert set(got.line_styles) == {"se_1", "se_2"}
        first, second = got.line_styles["se_1"], got.line_styles["se_2"]
        for patch in (first, second):
            assert set(patch) == {"size_pct", "color", "outline_color",
                                  "position_x", "position_y",
                                  "width_scale", "letter_spacing_pct"}
        assert first["color"] == "#FFD400"
        assert second["color"] == "#FFFFFF"
        assert second["size_pct"] == got.style["size_pct"]
        assert "按行对齐" in got.warnings[0]

    def test_主样式按停留时间最长的纯色组(self):
        got = probe_style(measurement(
            sample("黄字行", 0, 90),
            sample("白字行", 90, 110, color="#FFFFFF"),
        ), lines((0, 90, "黄字行"), (90, 110, "白字行")))

        assert got.style["color"] == "#FFD400"
        assert got.line_styles["se_2"]["color"] == "#FFFFFF"

    def test_描边颜色不同也覆盖(self):
        got = probe_style(measurement(
            sample("第一句", 0, 15),
            sample("红边行", 15, 30, color="#FFFFFF", outline="#F91739"),
        ), lines((0, 15, "第一句"), (15, 30, "红边行")))

        assert got.line_styles["se_2"]["color"] == "#FFFFFF"
        assert got.line_styles["se_2"]["outline_color"] == "#F91739"

    def test_颜色差一点点算同一组(self):
        got = probe_style(measurement(
            sample("第一句", 0, 30, color="#FBDD03"),
            sample("第二句", 30, 60, color="#FADC04"),
        ), lines((0, 30, "第一句"), (30, 60, "第二句")))

        assert got.line_styles["se_1"]["color"] == "#FBDD03"
        assert got.line_styles["se_2"]["color"] == "#FADC04"
        red = int(got.style["color"][1:3], 16)
        assert red > 230

    def test_位置离群按主位置落(self):
        got = probe_style(measurement(
            sample("歪行", 0, 15, x=0.59, y=0.666),
            sample("正常行", 15, 30),
        ), lines((0, 15, "歪行"), (15, 30, "正常行")))

        patch = got.line_styles["se_1"]
        assert patch["position_x"] == 0.5
        assert patch["position_y"] == 0.72

    def test_合并行字号平票取小的(self):
        got = probe_style(measurement(
            sample("重点句", 0, 20, size=6.8),
            sample("重点句", 20, 40, size=5.66),
            sample("普通句", 40, 60),
        ), lines((0, 40, "重点句"), (40, 60, "普通句")))

        assert got.line_styles["se_1"]["size_pct"] == 4.5

    def test_逐行只保留颜色_几何统一(self):
        got = probe_style(measurement(
            sample("白字行", 0, 30, color="#FDFDFD", width_scale=0.73, spacing=-0.5),
            sample("黄字行", 30, 60, width_scale=0.98, spacing=0.3),
        ), lines((0, 30, "白字行"), (30, 60, "黄字行")))

        white = got.line_styles["se_1"]
        assert white["width_scale"] == 1.0
        assert white["letter_spacing_pct"] == got.style["letter_spacing_pct"]
        assert got.line_styles["se_2"]["width_scale"] == 1.0

    def test_字宽不再逐行缩放(self):
        got = probe_style(measurement(
            sample("太宽行", 0, 15, width_scale=3.2),
            sample("太窄行", 15, 30, width_scale=0.1),
        ), lines((0, 15, "太宽行"), (15, 30, "太窄行")))

        assert got.line_styles["se_1"]["width_scale"] == 1.0
        assert got.line_styles["se_2"]["width_scale"] == 1.0

    def test_没测到的描边用主样式兜底(self):
        got = probe_style(measurement(
            sample("第一句", 0, 15),
            sample("缺描边行", 15, 30, outline=None),
        ), lines((0, 15, "第一句"), (15, 30, "缺描边行")))

        assert got.line_styles["se_2"]["outline_color"] == "#000000"


class TestRefuseStyle:
    def test_没有纯色样本退回全局样式(self):
        got = probe_style(measurement(sample("花字", pure=False)),
                          lines((0, 15, "花字")))
        assert isinstance(got, ProbeResult)
        assert got.style is None
        assert "花字" in got.warnings[0]

    def test_纯色样本太少不硬凑(self):
        got = probe_style(measurement(sample("第一句")), lines((0, 15, "第一句")))
        assert got.style is None
        assert "不够" in got.warnings[0]

    def test_置信度低不硬用(self):
        got = probe_style(measurement(sample("第一句", 0, 15),
                                      sample("第二句", 15, 30), confidence=0.2),
                          lines((0, 15, "第一句"), (15, 30, "第二句")))
        assert got.style is None
        assert "置信度" in got.warnings[0]

    def test_量测失败给空结果(self):
        got = probe_style(None, lines((0, 15, "第一句")))
        assert got.style is None
        assert got.warnings

    def test_花字行不写覆盖_落回主样式(self):
        got = probe_style(measurement(
            sample("第一句", 0, 30),
            sample("第二句", 30, 60),
            sample("花字行", 60, 90, color="#C54719", size=7.19, pure=False),
        ), lines((0, 30, "第一句"), (30, 60, "第二句"), (60, 90, "花字行")))

        assert "se_3" not in got.line_styles
        assert got.style["color"] == "#FFD400"
        assert any("花字" in warning for warning in got.warnings)

    def test_帧对不上按文字兜底匹配(self):
        got = probe_style(measurement(
            sample("第一句", 0, 15),
            sample("重点句", 100, 115, color="#FFFFFF"),
        ), lines((0, 15, "第一句"), (20, 35, "重点句")))

        assert got.line_styles["se_2"]["color"] == "#FFFFFF"

class TestCenterSnap:
    def test_量出来的水平位置偏右几个点_按画布中心落(self):
        """原片包围盒偶尔漏掉左侧字形，中心会偏右；字幕本身是居中排的。"""
        got = probe_style(
            measurement(sample("第一句", 0, 15, x=0.5333),
                        sample("第二句", 15, 30, x=0.5333),
                        main_style=main(x=0.5333)),
            lines((0, 15, "第一句"), (15, 30, "第二句")))

        assert got.style is not None
        assert got.style["position_x"] == 0.5
        assert got.line_styles["se_1"]["position_x"] == 0.5

    def test_明显偏左偏右的位置保留(self):
        got = probe_style(
            measurement(sample("第一句", 0, 15, x=0.62),
                        sample("第二句", 15, 30, x=0.62),
                        main_style=main(x=0.62)),
            lines((0, 15, "第一句"), (15, 30, "第二句")))

        assert got.style is not None
        assert got.style["position_x"] == 0.62
        assert got.line_styles["se_1"]["position_x"] == 0.62
