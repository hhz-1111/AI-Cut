"""字幕块边界规则（用户 2026-11-14 拍板）：

  · 外边界一帧不动；
  · 开头被切的那句完整烧（从块起点，文字不变），除非它同时跨过块尾；
  · 结尾被切的那句整句不烧（原片还有整句，烧了就是重复）；
  · 最后一条完整句的结束拉到块尾，**文字不动**；
  · 块内连续烧，不因为素材片（首尾相接的 broll）分界被切断。
"""

from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import merge_blocks, subtitle_lines


def script_with(*rows) -> VideoScript:
    return VideoScript(asset_id="v", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


def rows_of(lines: list[dict]) -> list[tuple[int, int, str]]:
    return [(row["start_frame"], row["end_frame"], row["text"]) for row in lines]


class TestStartBoundary:
    def test_开头被切的整句从块起点完整烧(self):
        # 这句 80-150，块从 100 开始：文字完整，起点提前到块首
        lines = subtitle_lines(script_with((80, 150, "前面没盖住的那半句")), [(100, 220)])

        assert rows_of(lines) == [(100, 220, "前面没盖住的那半句")]

    def test_同时跨过块首块尾的整句不烧(self):
        lines = subtitle_lines(script_with((80, 260, "两头都跨出去")), [(100, 220)])

        assert lines == []


class TestEndBoundary:
    def test_结尾被切的整句不烧(self):
        # 这句 200-260，块到 220：后面原片还会完整显示，烧了就是重复
        lines = subtitle_lines(
            script_with((100, 200, "块内完整句"), (200, 260, "结尾半句")), [(100, 220)])

        assert rows_of(lines) == [(100, 220, "块内完整句")]

    def test_最后一条完整句拉满到块尾_文字不变(self):
        lines = subtitle_lines(script_with((100, 180, "最后一条完整句")), [(100, 260)])

        assert rows_of(lines) == [(100, 260, "最后一条完整句")]

    def test_拉满只改结束时间_不改文字(self):
        lines = subtitle_lines(script_with((100, 180, "48的学员陈姐瘦了11cm")),
                               [(100, 300)])

        assert lines[0]["text"] == "48的学员陈姐瘦了11cm"
        assert lines[0]["end_frame"] == 300


class TestBlockContinuity:
    def test_首尾相接的素材片合并成一块_字幕不被切断(self):
        # 一句话 130-190 跨过两条 broll 的分界 160：块内连续烧，不拆成两条
        lines = subtitle_lines(script_with((130, 190, "这一句跨过素材片分界")),
                               [(100, 160), (160, 220)])

        assert rows_of(lines) == [(130, 220, "这一句跨过素材片分界")]

    def test_小空档接上_大空档不动(self):
        lines = subtitle_lines(
            script_with((100, 140, "前一句"), (145, 180, "后一句"), (230, 260, "很远的一句")),
            [(100, 260)])

        rows = rows_of(lines)
        assert rows[0] == (100, 145, "前一句")   # 5 帧小空档接上
        assert rows[1][1] == 180                 # 40 帧大空档不动
        assert rows[2][2] == "很远的一句"

    def test_块内同文合并成一条(self):
        lines = subtitle_lines(
            script_with((100, 120, "从事普拉提教学"), (120, 140, "从事普拉提教学")),
            [(100, 200)])

        assert rows_of(lines) == [(100, 200, "从事普拉提教学")]

    def test_两行字幕原样保留换行(self):
        lines = subtitle_lines(script_with((100, 160, "48岁学员陈姐\n跟着练了20分钟")),
                               [(100, 200)])

        assert lines[0]["text"] == "48岁学员陈姐\n跟着练了20分钟"


class TestMergeBlocks:
    def test_首尾相接合并_有空档不合并(self):
        assert merge_blocks([(100, 160), (160, 220), (230, 300)]) == [
            (100, 220), (230, 300)]

    def test_乱序输入也按时间排好(self):
        assert merge_blocks([(160, 220), (100, 160)]) == [(100, 220)]

    def test_区间原样返回_不改边界(self):
        assert merge_blocks([(10, 20)]) == [(10, 20)]

    def test_长度为零的区间丢掉(self):
        assert merge_blocks([(10, 10), (20, 30)]) == [(20, 30)]
