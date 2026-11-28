"""SRT 解析/生成：外部字幕导入的时间与文字口径。

外部 SRT 是用户手里的"准确字幕"，导入时只做时间换算和放不下时的裁剪，
文字一个字都不能改（去掉 <i>/<b>/<font> 这类简单标签除外）。
"""

import pytest

from server.domain.video.subtitle_srt import (
    SrtCue,
    cues_to_lines,
    format_ms,
    lines_to_srt,
    parse_srt,
)

STANDARD = """1
00:00:01,000 --> 00:00:03,000
第一句

2
00:00:04,000 --> 00:00:06,500
第二句
"""


class TestParse:
    def test_标准两块(self):
        cues = parse_srt(STANDARD)

        assert cues == [SrtCue(1000, 3000, "第一句"), SrtCue(4000, 6500, "第二句")]

    def test_序号行可以缺(self):
        content = "00:00:01,000 --> 00:00:02,000\n没有序号\n"

        assert parse_srt(content) == [SrtCue(1000, 2000, "没有序号")]

    def test_多行文本要保留换行(self):
        content = STANDARD.replace("第二句", "第二句上\n第二句下")

        assert parse_srt(content)[1].text == "第二句上\n第二句下"

    def test_BOM和CRLF(self):
        content = "\ufeff" + STANDARD.replace("\n", "\r\n")

        assert len(parse_srt(content)) == 2

    def test_去掉简单HTML标签只留文字(self):
        content = STANDARD.replace("第一句", "<i>斜体</i><font color=red>红字</font>")

        assert parse_srt(content)[0].text == "斜体红字"

    def test_末尾没有空行也认(self):
        assert len(parse_srt(STANDARD.strip())) == 2

    def test_空文本块跳过(self):
        content = "1\n00:00:01,000 --> 00:00:02,000\n<i></i>\n\n2\n00:00:03,000 --> 00:00:04,000\n有字"

        assert [cue.text for cue in parse_srt(content)] == ["有字"]

    def test_分隔符是点也认(self):
        content = "1\n00:00:01.500 --> 00:00:02.250\n点分隔\n"

        assert parse_srt(content)[0].start_ms == 1500

    def test_时间反了要报第几块(self):
        content = "1\n00:00:01,000 --> 00:00:02,000\n好的\n\n2\n00:00:05,000 --> 00:00:04,000\n反了"

        with pytest.raises(ValueError) as err:
            parse_srt(content)

        assert "第 2 个" in str(err.value)
        assert "不晚于" in str(err.value)

    def test_时间轴行看不懂要报第几块(self):
        content = "1\n00:00:01,000 --> 00:00:03,000\n好的\n\n2\n不是时间\n第二块"

        with pytest.raises(ValueError) as err:
            parse_srt(content)

        assert "第 2 个" in str(err.value)
        assert "时间轴" in str(err.value)

    def test_只有序号没有时间轴要报错(self):
        with pytest.raises(ValueError, match="缺少时间轴"):
            parse_srt("1\n")

    def test_空内容就是空列表(self):
        assert parse_srt("") == []
        assert parse_srt("   \n\n ") == []


class TestCuesToLines:
    def test_毫秒转帧号(self):
        lines, warnings = cues_to_lines(
            [SrtCue(1000, 2000, "一"), SrtCue(2000, 3500, "二")], 30, 600)

        assert [(line["start_frame"], line["end_frame"]) for line in lines] == [
            (30, 60), (60, 105)]
        assert warnings == []

    def test_行带_id_和来源(self):
        lines, _warnings = cues_to_lines([SrtCue(1000, 2000, "一")], 30, 600)

        assert lines[0] == {"id": "se_1", "start_frame": 30, "end_frame": 60,
                            "text": "一", "origin": "imported",
                            "source": "imported"}

    def test_超出成片时长裁到结尾(self):
        lines, warnings = cues_to_lines([SrtCue(19000, 25000, "超长")], 30, 600)

        assert lines[0]["end_frame"] == 600
        assert "裁到结尾" in warnings[0]

    def test_重叠裁成首尾相接(self):
        lines, warnings = cues_to_lines(
            [SrtCue(1000, 3000, "前"), SrtCue(2500, 4000, "后")], 30, 600)

        assert lines[0]["end_frame"] == lines[1]["start_frame"] == 90
        assert "重叠" in warnings[0]

    def test_裁完没有时长就跳过(self):
        lines, warnings = cues_to_lines(
            [SrtCue(5000, 6000, "正常"), SrtCue(5800, 6000, "被压没")], 30, 600)

        assert len(lines) == 1
        assert any("已跳过" in warning for warning in warnings)

    def test_乱序输入按开始时间排好(self):
        lines, _warnings = cues_to_lines(
            [SrtCue(3000, 4000, "后"), SrtCue(1000, 2000, "前")], 30, 600)

        assert [line["text"] for line in lines] == ["前", "后"]
        assert [line["id"] for line in lines] == ["se_1", "se_2"]

    def test_空输入(self):
        assert cues_to_lines([], 30, 600) == ([], [])


class TestLinesToSrt:
    def test_标准格式(self):
        lines = [{"id": "se_1", "start_frame": 30, "end_frame": 60, "text": "第一句"}]

        assert lines_to_srt(lines, 30) == (
            "1\n00:00:01,000 --> 00:00:02,000\n第一句\n")

    def test_多行文本原样写进去(self):
        lines = [{"id": "se_1", "start_frame": 0, "end_frame": 60,
                  "text": "上\n下"}]

        assert "上\n下" in lines_to_srt(lines, 30)

    def test_按开始时间排序(self):
        lines = [{"id": "b", "start_frame": 60, "end_frame": 90, "text": "后"},
                 {"id": "a", "start_frame": 0, "end_frame": 30, "text": "前"}]

        text = lines_to_srt(lines, 30)

        assert text.index("前") < text.index("后")
        assert text.startswith("1\n00:00:00,000")

    def test_空字幕导出空串(self):
        assert lines_to_srt([], 30) == ""

    def test_毫秒格式补零(self):
        assert format_ms(0) == "00:00:00,000"
        assert format_ms(61_500) == "00:01:01,500"
        assert format_ms(3_723_045) == "01:02:03,045"


class TestRoundTrip:
    def test_导出再解析回来时间对得上(self):
        lines = [{"id": "se_1", "start_frame": 30, "end_frame": 60, "text": "第一句"},
                 {"id": "se_2", "start_frame": 90, "end_frame": 120, "text": "第二句"}]

        cues = parse_srt(lines_to_srt(lines, 30))

        assert [(cue.start_ms, cue.end_ms) for cue in cues] == [
            (1000, 2000), (3000, 4000)]
        assert [cue.text for cue in cues] == ["第一句", "第二句"]

    def test_导入再导出文字不变(self):
        cues = parse_srt(STANDARD)

        lines, _warnings = cues_to_lines(cues, 30, 600)
        exported = lines_to_srt(lines, 30)

        assert "第一句" in exported
        assert "第二句" in exported
        assert [cue.text for cue in parse_srt(exported)] == ["第一句", "第二句"]
