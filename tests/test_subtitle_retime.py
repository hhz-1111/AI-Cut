"""拖空镜区间时的字幕保留（retime）：文字不丢、夹进新区间、空出来的缝按文案补。"""

from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import (
    retime_lines,
    uncovered_ranges,
)


def _line(start: int, end: int, text: str, **extra) -> dict:
    return {"id": f"se_{start}", "start_frame": start, "end_frame": end,
            "text": text, **extra}


def _script(*rows) -> VideoScript:
    return VideoScript(asset_id="sample", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


class TestRetimeLines:
    def test_区间变短_字幕夹短但文字不动(self):
        lines = [_line(30, 60, "手打的字")]

        result = retime_lines(lines, [(30, 45)], _script((30, 60, "脚本原句")))

        assert [row["text"] for row in result] == ["手打的字"]
        assert result[0]["end_frame"] == 45

    def test_区间变长_空出来的地方按文案补(self):
        lines = [_line(30, 45, "手打的字")]

        result = retime_lines(lines, [(30, 90)], _script((30, 45, "脚本A"), (45, 90, "补的句子")))

        assert result[0]["text"] == "手打的字"
        assert any("补的句子" in row["text"] for row in result)
        assert result[-1]["end_frame"] == 90

    def test_拿不到旧区间时仍按旧行为丢掉区间外的行(self):
        """apply-plan 这类不知道"改之前长什么样"的入口没有 old_ranges，行为不变。"""
        lines = [_line(0, 10, "片头"), _line(30, 40, "要留的")]

        result = retime_lines(lines, [(30, 60)], None)

        assert [row["text"] for row in result] == ["要留的"]

    def test_旧区间外的用户字幕原样保留(self):
        """用户手建在空镜间隙的字幕：空镜写回不能偷偷删（审计 BUG-2）。"""
        lines = [_line(0, 10, "空镜外的"), _line(30, 40, "区间内的")]

        result = retime_lines(lines, [(30, 60)], None, old_ranges=[(30, 60)])

        assert [row["text"] for row in result] == ["空镜外的", "区间内的"]
        assert [(row["start_frame"], row["end_frame"]) for row in result] == [(0, 10), (30, 40)]

    def test_旧区间被删掉的行照样删(self):
        """落在旧区间里、但那段这次没了 —— 画面回原片，行不能留（行为不变）。"""
        lines = [_line(0, 10, "旧区间里的"), _line(30, 40, "保留区间的")]

        result = retime_lines(lines, [(30, 60)], None, old_ranges=[(0, 20), (30, 60)])

        assert [row["text"] for row in result] == ["保留区间的"]

    def test_没文案时保留文字但不再生成(self):
        lines = [_line(30, 40, "手打的字")]

        result = retime_lines(lines, [(30, 60)], None)

        assert [row["text"] for row in result] == ["手打的字"]
        assert result[0]["end_frame"] == 40

    def test_保留行沿用旧_id_新行才发新号(self):
        """审计 BUG-5：整轨重排 id 会让前端选中态失效、外部引用漂移。"""
        result = retime_lines([_line(30, 40, "A"), _line(40, 50, "B")], [(30, 60)], None)

        assert [row["id"] for row in result] == ["se_30", "se_40"]

    def test_拉长时只补新增覆盖段_不复活旧区间里删出来的缝(self):
        """审计 BUG-4：旧区间里用户删掉的那段不能按源片文案补回来。"""
        lines = [_line(30, 40, "手打的A")]

        result = retime_lines(lines, [(30, 90)],
                             _script((30, 40, "脚本A"), (40, 70, "用户删掉的"),
                                     (70, 90, "新盖住的")),
                             old_ranges=[(30, 70)])

        assert [row["text"] for row in result] == ["手打的A", "新盖住的"]


class TestClampAcrossAdjacentRanges:
    """相邻空镜首尾相接，字幕跨在接缝上不能被第一段"短重叠"判死。

    用户 2026-11-28 报的线上 bug：关闭字幕跟随后删一段空镜，别的段字幕也被删
    （se_5 114–156 跟 0–123 只重叠 9 帧、跟 123–245 重叠 33 帧，旧代码取第一个
    区间 → 夹完 9 帧 < MIN_CLAMPED_FRAMES 直接丢）。这里用单测钉住。
    """

    RANGES = [(0, 123), (123, 245), (245, 368)]

    def test_跨接缝的行原样保留_时间文字id不动(self):
        lines = [_line(114, 156, "运动的呼吸方法")]

        result = retime_lines(lines, self.RANGES, None, old_ranges=self.RANGES)

        assert [(row["id"], row["start_frame"], row["end_frame"], row["text"])
                for row in result] == [("se_114", 114, 156, "运动的呼吸方法")]

    def test_接缝另一侧更长的行夹到最长的一侧(self):
        # 700–770 只被 650–735 盖住 35 帧、被 735–760 盖住 25 帧（760–770 露在外）
        result = retime_lines([_line(700, 770, "跨接缝")], [(650, 735), (735, 760)], None)

        assert [(row["start_frame"], row["end_frame"]) for row in result] == [(700, 735)]

    def test_所有重叠都是残句才丢(self):
        # 240–280 只被 123–245 盖住 5 帧，其余露在原片上 → 残句，丢掉
        result = retime_lines([_line(240, 280, "残句")], [(0, 123), (123, 245)], None,
                             old_ranges=[(0, 123), (123, 245)])

        assert result == []

    def test_删中间段_只删被删段的行_其他段原样保留(self):
        """用户场景：删 200–300 这段，只有这段自己的字幕消失；别的段一帧不动。"""
        ranges = [(0, 100), (100, 200), (200, 300), (300, 400)]
        lines = [_line(80, 120, "跨接缝A"),   # 跨 100，两边都保留 → 不动
                 _line(150, 180, "保留段B"),  # 100–200 里 → 不动
                 _line(220, 260, "被删段C"),  # 200–300 里 → 删
                 _line(190, 210, "跨界D"),    # 跨被删段的起点 → 夹到保留侧
                 _line(320, 360, "保留段E")]  # 300–400 里 → 不动
        kept_ranges = [(0, 100), (100, 200), (300, 400)]

        result = retime_lines(lines, kept_ranges, None, old_ranges=ranges)

        by_id = {row["id"]: row for row in result}
        assert [row["id"] for row in result] == ["se_80", "se_150", "se_190", "se_320"]
        assert (by_id["se_80"]["start_frame"], by_id["se_80"]["end_frame"]) == (80, 120)
        assert (by_id["se_150"]["start_frame"], by_id["se_150"]["end_frame"]) == (150, 180)
        assert (by_id["se_190"]["start_frame"], by_id["se_190"]["end_frame"]) == (190, 200)
        assert (by_id["se_320"]["start_frame"], by_id["se_320"]["end_frame"]) == (320, 360)
        assert by_id["se_80"]["text"] == "跨接缝A"


class TestUncoveredRanges:
    def test_找出没字幕的缝(self):
        gaps = uncovered_ranges([_line(30, 40, "A"), _line(50, 60, "B")], [(30, 60)],
                                min_gap=1)

        assert gaps == [(40, 50)]

    def test_太短的缝不值得补(self):
        """10 帧（0.33 秒）以内的缝一闪而过，不单独生成一条字幕。"""
        gaps = uncovered_ranges([_line(30, 40, "A"), _line(45, 60, "B")], [(30, 60)])

        assert gaps == []

    def test_区间边界也算缺口(self):
        gaps = uncovered_ranges([_line(35, 50, "A")], [(30, 60)], min_gap=1)

        assert gaps == [(30, 35), (50, 60)]
