"""生成替换段字幕：**不再做 16 格断句重排**，保持原片上屏行 1:1。

2026-11-14 用户拍板：切句跟原片一致，不把长行拆成多条 cue；
行太宽靠缩字号解决（`domain.subtitle.fit_width`，出片和预览共用）。
手动"断句重排"仍是用户显式点的动作，走 `subtitle_reflow`，不受影响。
"""

from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import subtitle_lines

LONG_TEXT = "今天我们来练习一个非常重要的动作大家跟我一起做"


def script_with(*rows) -> VideoScript:
    return VideoScript(asset_id="v", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


def texts_of(lines: list[dict]) -> str:
    return "".join(line["text"] for line in lines)


class TestGeneratedLinesStayWhole:
    def test_长句不再被拆成多条(self):
        lines = subtitle_lines(script_with((0, 300, LONG_TEXT)), [(0, 300)])

        assert [line["text"] for line in lines] == [LONG_TEXT]
        assert lines[0]["start_frame"] == 0
        assert lines[0]["end_frame"] == 300

    def test_id_唯一(self):
        lines = subtitle_lines(script_with((0, 300, LONG_TEXT)), [(0, 300)])

        assert [line["id"] for line in lines] == [
            f"se_{index}" for index in range(1, len(lines) + 1)]

    def test_短句保持原样(self):
        lines = subtitle_lines(script_with((0, 60, "短句")), [(0, 60)])

        assert [(line["text"], line["start_frame"], line["end_frame"])
                for line in lines] == [("短句", 0, 60)]

    def test_上屏行数不受帧率影响(self):
        """1:1 就是 1:1：30fps 和 60fps 都是同一条上屏一行，不拆。"""
        at_30 = subtitle_lines(script_with((0, 20, LONG_TEXT)), [(0, 20)], 30)
        at_60 = subtitle_lines(script_with((0, 20, LONG_TEXT)), [(0, 20)], 60)

        assert [line["text"] for line in at_30] == [LONG_TEXT]
        assert [line["text"] for line in at_60] == [LONG_TEXT]

    def test_每个替换区间的结尾都保住(self):
        lines = subtitle_lines(
            script_with((0, 100, LONG_TEXT), (200, 300, LONG_TEXT)),
            [(0, 100), (200, 300)])

        assert {line["end_frame"] for line in lines} >= {100, 300}
        assert texts_of(lines) == LONG_TEXT + LONG_TEXT

    def test_文字一个字都不改(self):
        """OCR 读到什么就烧什么，不补标点、不改写。"""
        lines = subtitle_lines(script_with((0, 60, "48的学员陈姐瘦了11cm")), [(0, 60)])

        assert lines[0]["text"] == "48的学员陈姐瘦了11cm"
