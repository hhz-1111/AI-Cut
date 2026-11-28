"""数字人字幕纯函数：去标点、16 格断行、整轨时间分配。

契约列了 6 点硬约束（见 P2_PHASE2_CONTRACT_2026-11-18.md §3.2）：
去标点、每行 ≤16 格、帧首尾相接且总数不变、长句会拆、空文案返回 []、
时间单调不重叠。这里逐条盯住。
"""

import pytest

from server.domain.digital_human.transcript import (
    default_style,
    strip_punctuation,
    subtitles_of,
    timed_clauses,
)
from server.domain.subtitle.style_spec import SubtitleStyleSpec
from server.domain.video.subtitle_reflow import MAX_CUE_CELLS, display_width

TEXT = ("大家好，我是示例老师乙。今天分享一个特别重要的动作。"
        "肩颈僵硬的朋友，每天坚持练五分钟，体态会越来越挺拔。")
# 22 个中文字，按 16 格必然拆成两条
LONG_SENTENCE = "今天我们来练习一个非常重要的动作大家跟我一起做"


class TestStripPunctuation:
    def test_去掉中文标点和空白(self):
        assert strip_punctuation("大家好， 我是示例老师乙！") == "大家好我是示例老师乙"

    def test_去掉引号括号和英文标点(self):
        assert strip_punctuation("他说：“Hello, world!”（重点）") == "他说Helloworld重点"

    def test_去完是空的(self):
        assert strip_punctuation("") == ""
        assert strip_punctuation("，。！？……") == ""


class TestTimedClauses:
    def test_按标点切块_raw_保留标点(self):
        clauses = timed_clauses("大家好，我是示例老师乙！", 10)

        assert [item["raw"] for item in clauses] == ["大家好，", "我是示例老师乙！"]
        assert [item["text"] for item in clauses] == ["大家好", "我是示例老师乙"]
        assert [item["index"] for item in clauses] == [0, 1]

    def test_时间首尾相接_总和等于总时长(self):
        clauses = timed_clauses(TEXT, 32.5)

        assert clauses[0]["start_sec"] == 0.0
        assert clauses[-1]["end_sec"] == pytest.approx(32.5)
        for left, right in zip(clauses, clauses[1:]):
            assert left["end_sec"] == right["start_sec"]
        for item in clauses:
            assert item["start_sec"] < item["end_sec"]
            assert item["duration_sec"] == pytest.approx(
                item["end_sec"] - item["start_sec"])
        assert sum(item["duration_sec"] for item in clauses) == pytest.approx(32.5)

    def test_长块分到更多时间(self):
        clauses = timed_clauses("短句。这是一个明显更长的句子。", 10)

        assert clauses[1]["duration_sec"] > clauses[0]["duration_sec"]

    def test_没有标点时整段一块(self):
        clauses = timed_clauses("今天我们来练习一个重要的动作", 8)

        assert len(clauses) == 1
        assert clauses[0]["start_sec"] == 0
        assert clauses[0]["end_sec"] == pytest.approx(8)

    @pytest.mark.parametrize("text,duration", [("", 10), ("，。！", 10), ("大家好", 0)])
    def test_空文案或没时长返回空列表(self, text, duration):
        assert timed_clauses(text, duration) == []

    def test_不传语音段时和原来完全一样(self):
        assert timed_clauses(TEXT, 32.5) == timed_clauses(TEXT, 32.5, None)

    def test_有语音段时边界吸到真实停顿(self):
        spans = [(0.0, 2.8), (3.2, 5.8), (6.2, 9.0)]

        clauses = timed_clauses("第一句。第二句。第三句。", 9, speech_spans=spans)

        assert [item["end_sec"] for item in clauses[:-1]] == pytest.approx([3.0, 6.0])

    def test_停顿太远就不硬吸(self):
        spans = [(0.0, 1.0), (1.4, 9.0)]

        clauses = timed_clauses("第一句。第二句。第三句。", 9, speech_spans=spans)

        ends = [item["end_sec"] for item in clauses]
        assert ends == pytest.approx([3.0, 6.0, 9.0])
        assert all(left["end_sec"] == right["start_sec"]
                   for left, right in zip(clauses, clauses[1:]))


class TestSubtitlesOf:
    def test_每行不超宽且不丢字(self):
        lines = subtitles_of(TEXT, 900, 30)

        assert lines
        assert all(display_width(item["text"]) <= MAX_CUE_CELLS + 1e-9
                   for item in lines)
        assert "".join(item["text"] for item in lines) == strip_punctuation(TEXT)

    def test_帧首尾相接_总帧数严格不变(self):
        lines = subtitles_of(TEXT, 900, 30)

        assert lines[0]["start_frame"] == 0
        assert lines[-1]["end_frame"] == 900
        for left, right in zip(lines, lines[1:]):
            assert left["end_frame"] == right["start_frame"]
        assert all(item["end_frame"] > item["start_frame"] for item in lines)
        assert sum(item["end_frame"] - item["start_frame"]
                   for item in lines) == 900

    def test_id_从_sub_000_递增(self):
        lines = subtitles_of(TEXT, 900, 30)

        assert [item["id"] for item in lines] == [
            f"sub_{index:03d}" for index in range(len(lines))]

    def test_长句会拆成多条(self):
        lines = subtitles_of(LONG_SENTENCE, 100, 30)

        assert len(lines) > 1
        assert "".join(item["text"] for item in lines) == LONG_SENTENCE
        assert all(display_width(item["text"]) <= MAX_CUE_CELLS + 1e-9
                   for item in lines)

    def test_帧数不够也要守住_16_格(self):
        """22 个字只给 10 帧：reflow 会拒绝拆行，这里必须退回按格硬切。"""
        lines = subtitles_of(LONG_SENTENCE, 10, 30)

        assert len(lines) > 1
        assert all(display_width(item["text"]) <= MAX_CUE_CELLS + 1e-9
                   for item in lines)
        assert lines[0]["start_frame"] == 0
        assert lines[-1]["end_frame"] == 10
        assert sum(item["end_frame"] - item["start_frame"]
                   for item in lines) == 10

    def test_同一份输入结果稳定(self):
        assert subtitles_of(TEXT, 900, 30) == subtitles_of(TEXT, 900, 30)

    @pytest.mark.parametrize("text,duration_frames",
                             [("", 300), ("，。！？", 300), ("大家好", 0)])
    def test_空文案或没帧数返回空列表(self, text, duration_frames):
        assert subtitles_of(text, duration_frames, 30) == []


class TestDefaultStyle:
    def test_复用工程级字幕样式默认值(self):
        assert default_style() == SubtitleStyleSpec().to_dict()

    def test_竖屏默认位置和字号都在(self):
        style = default_style()

        assert style["font"]
        assert style["position_x"] == pytest.approx(0.5083)
        assert style["position_y"] == pytest.approx(0.66)
        assert style["size_pct"] == pytest.approx(4.375)
