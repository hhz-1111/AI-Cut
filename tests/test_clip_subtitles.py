"""剪辑之后字幕怎么重排（纯函数，不碰接口和 ffmpeg）。

两条口径（用户拍板，见 HANDOFF §4.3）：
  · 默认字幕**不跟片段一起删**：留在原成片帧号上，只有超出新成片时长的才截断/删掉；
  · 一起前移：删除区之后的行按累计删除长度前移，跨删除区的行截断在删除区起点。
"""

from server.domain.subtitle.subtitle_plan import reflow_lines

RANGES = [(300, 420)]   # 旧成片帧号上被删掉的那 120 帧


def _line(start: int, end: int, text: str = "一句话") -> dict:
    return {"id": f"sub_{start}", "start_frame": start, "end_frame": end,
            "text": text}


class Test原地方不动:
    def test_在删除区之前的行一个字不动(self):
        line = _line(0, 60)

        result = reflow_lines([line], RANGES, new_duration=480)

        assert result.lines == [line]
        assert result.not_moved == 0

    def test_跨删除区的行也不动(self):
        """图省事删掉的话，用户会觉得"我改过的字幕怎么没了"。"""
        line = _line(250, 350)

        result = reflow_lines([line], RANGES, new_duration=480)

        assert result.lines == [line]

    def test_超出新时长的尾巴截断(self):
        result = reflow_lines([_line(400, 500)], RANGES, new_duration=480)

        assert result.lines[0]["end_frame"] == 480

    def test_整条超出新时长就删掉(self):
        result = reflow_lines([_line(500, 600)], RANGES, new_duration=480)

        assert result.lines == []
        assert result.dropped == 1

    def test_没跟着动的行数用来弹提示(self):
        lines = [_line(0, 60), _line(250, 350), _line(400, 470)]

        result = reflow_lines(lines, RANGES, new_duration=480)

        assert result.not_moved == 1      # 只有 400 那条在删除区之后
        assert result.moved == 0


class Test一起前移:
    def test_删除区之后的行前移(self):
        result = reflow_lines([_line(540, 600)], RANGES, new_duration=480, shift=True)

        assert (result.lines[0]["start_frame"], result.lines[0]["end_frame"]) == \
            (420, 480)
        assert result.moved == 1

    def test_跨删除区的行截断在删除区起点(self):
        lines = [_line(250, 350), _line(400, 500)]

        result = reflow_lines(lines, RANGES, new_duration=480, shift=True)

        assert (result.lines[0]["start_frame"], result.lines[0]["end_frame"]) == \
            (250, 300)
        assert (result.lines[1]["start_frame"], result.lines[1]["end_frame"]) == \
            (300, 380)

    def test_整条落在删除区里就删掉(self):
        result = reflow_lines([_line(310, 400)], RANGES, new_duration=480, shift=True)

        assert result.lines == []
        assert result.dropped == 1

    def test_前面没被删的行不动(self):
        line = _line(0, 60)

        result = reflow_lines([line], RANGES, new_duration=480, shift=True)

        assert result.lines == [line]
        assert result.moved == 0

    def test_多段删除按累计长度前移(self):
        result = reflow_lines([_line(700, 800)], [(300, 420), (500, 600)],
                              new_duration=500, shift=True)

        assert (result.lines[0]["start_frame"], result.lines[0]["end_frame"]) == \
            (480, 580)


class Test没删东西:
    def test_空删除区什么都不改(self):
        lines = [_line(0, 60), _line(400, 500)]

        result = reflow_lines(lines, [], new_duration=600)

        assert result.lines == lines
        assert (result.dropped, result.moved, result.not_moved) == (0, 0, 0)
