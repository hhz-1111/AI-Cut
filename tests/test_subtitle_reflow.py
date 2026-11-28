"""字幕断句重排引擎：宽度、断点优先级、时间分配、字段/id 保留。

这些规则跟编辑器上屏预览必须一致（中文 16 格 ≈ 英文 42 字符），
所以测试盯的是"不丢字、不超宽、时间不断、总时长不变"这几条硬约束。
"""

from server.domain.video.subtitle_reflow import (
    LATIN_CELL_WIDTH,
    MAX_CUE_CELLS,
    _bracket_inside_map,
    _is_bad_cut,
    cell_width_of,
    display_width,
    reflow_lines,
    split_text_to_cues,
)

CHINESE_20 = "一二三四五六七八九十一二三四五六七八九十"
CHINESE_22 = "今天我们来练习一个非常重要的动作大家跟我一起做"
# 22 个中文字：按 16 格会拆成 16 + 6 两段
TWO_CUE_TEXT = CHINESE_22


def line(text: str, start: int = 100, end: int = 200, id: str = "line_1",
         **extra) -> dict:
    return {"id": id, "start_frame": start, "end_frame": end, "text": text, **extra}


class TestDisplayWidth:
    def test_中文一格一个(self):
        assert display_width("中文") == 2.0

    def test_英文数字空格按_16分之42_算(self):
        assert cell_width_of("a") == LATIN_CELL_WIDTH
        assert cell_width_of("1") == LATIN_CELL_WIDTH
        assert cell_width_of(" ") == LATIN_CELL_WIDTH
        assert display_width("abc") == 3 * LATIN_CELL_WIDTH

    def test_纯英文_42_字符正好一行(self):
        assert MAX_CUE_CELLS <= display_width("a" * 42) <= MAX_CUE_CELLS + 1e-9
        assert display_width("a" * 43) > MAX_CUE_CELLS

    def test_全角标点也算一格(self):
        assert display_width("，。！？") == 4.0


class TestSplitText:
    def test_短句不切(self):
        assert split_text_to_cues("今天价格很划算") == ["今天价格很划算"]

    def test_超长中文按最大格数硬切(self):
        cues = split_text_to_cues(CHINESE_20)

        assert "".join(cues) == CHINESE_20
        assert [display_width(cue) for cue in cues] == [16.0, 4.0]

    def test_优先在句末标点断(self):
        text = "一二三四五六七八九十。一二三四五六七八九十。"

        assert split_text_to_cues(text) == ["一二三四五六七八九十。",
                                          "一二三四五六七八九十。"]

    def test_没有句末标点优先在逗号断(self):
        text = "一二三四五六七八，一二三四五六七八"

        assert split_text_to_cues(text) == ["一二三四五六七八，", "一二三四五六七八"]

    def test_英文优先在空格断(self):
        text = "action one action two action three action four"

        cues = split_text_to_cues(text)

        assert "".join(cues) == text
        assert cues[0].endswith(" "), "空格是优先断点，断在空格后面"
        assert all(display_width(cue) <= MAX_CUE_CELLS + 1e-9 for cue in cues)

    def test_每段都不超宽且不丢字(self):
        for text in (CHINESE_20, CHINESE_22,
                     "（一二三四五六七八九十）一二三四五六七八九十",
                     "Mixed 中英文 12345 混排在 一起 测试"):
            cues = split_text_to_cues(text)
            assert "".join(cues) == text
            assert all(cue for cue in cues)
            assert all(display_width(cue) <= MAX_CUE_CELLS + 1e-9 for cue in cues)


class TestBadCut:
    """不能切的位置：数字中间、数字+单位、括号内部、英文单词中间。"""

    def test_数字中间不能切(self):
        inside = _bracket_inside_map("每天做10个动作")

        assert _is_bad_cut("每天做10个动作", 4, inside)      # 1|0
        assert _is_bad_cut("每天做10个动作", 5, inside)      # 0|个

    def test_数字和单位之间不能切(self):
        inside = _bracket_inside_map("每天做10个动作")

        assert _is_bad_cut("每天做10个动作", 5, inside)

    def test_括号内部不能切(self):
        text = "（内容）动作"
        inside = _bracket_inside_map(text)

        assert _is_bad_cut(text, 2, inside)
        assert not _is_bad_cut(text, 4, inside)             # 右括号之后可以切

    def test_英文单词中间不能切(self):
        inside = _bracket_inside_map("hello world")

        assert _is_bad_cut("hello world", 2, inside)
        assert not _is_bad_cut("hello world", 6, inside)    # 空格之后可以切


class TestReflowLines:
    def test_长句拆成多段_时间连续且总长不变(self):
        lines = [line(TWO_CUE_TEXT, start=100, end=200)]

        result, changed = reflow_lines(lines, 30)

        assert changed is True
        assert len(result) > 1
        assert "".join(piece["text"] for piece in result) == TWO_CUE_TEXT
        assert result[0]["start_frame"] == 100
        assert result[-1]["end_frame"] == 200
        for left, right in zip(result, result[1:]):
            assert left["end_frame"] == right["start_frame"]
        assert sum(piece["end_frame"] - piece["start_frame"] for piece in result) == 100
        assert all(piece["end_frame"] - piece["start_frame"] >= 6 for piece in result)

    def test_每段都不超过_16_格(self):
        lines = [line(TWO_CUE_TEXT)]

        result, _changed = reflow_lines(lines, 30)

        assert all(display_width(piece["text"]) <= MAX_CUE_CELLS + 1e-9
                   for piece in result)

    def test_首段保留原_id_新段_sr_编号且唯一(self):
        lines = [line(TWO_CUE_TEXT, id="se_7")]

        result, _changed = reflow_lines(lines, 30)

        assert result[0]["id"] == "se_7"
        assert result[1]["id"] == "sr_1"
        ids = [piece["id"] for piece in result]
        assert len(ids) == len(set(ids))

    def test_新_id_跳过已被占用的编号(self):
        lines = [line(TWO_CUE_TEXT, id="line_1"), line("短句", id="sr_1")]

        result, _changed = reflow_lines(lines, 30)

        assert result[1]["id"] == "sr_2"
        assert len({piece["id"] for piece in result}) == len(result)

    def test_没有原_id_时也发唯一编号(self):
        lines = [line(TWO_CUE_TEXT, id="")]

        result, _changed = reflow_lines(lines, 30)

        ids = [piece["id"] for piece in result]
        assert ids[0] == "sr_1"
        assert len(ids) == len(set(ids))

    def test_保留原行所有字段(self):
        original = line(TWO_CUE_TEXT, color="#F8DF11", outline_color="#0000FF",
                        style_override={"size": 2}, pos_override={"x": 0.5},
                        char_times=[{"frame": 1}])

        result, _changed = reflow_lines([original], 30)

        for piece in result:
            assert piece["color"] == "#F8DF11"
            assert piece["outline_color"] == "#0000FF"
            assert piece["style_override"] == {"size": 2}
            assert piece["pos_override"] == {"x": 0.5}
            assert piece["char_times"] == [{"frame": 1}]

    def test_不需要拆时返回原列表对象(self):
        lines = [line("短句"), line("也很短")]

        result, changed = reflow_lines(lines, 30)

        assert changed is False
        assert result is lines

    def test_多行里只拆超长的那些(self):
        short = line("短句", start=0, end=30, id="a")
        long = line(TWO_CUE_TEXT, start=30, end=130, id="b")

        result, changed = reflow_lines([short, long], 30)

        assert changed is True
        assert result[0] is short
        assert result[1]["id"] == "b"
        assert result[1]["start_frame"] == 30

    def test_时长不够拆时保持原行(self):
        """3 段至少要 18 帧；只有 10 帧就整行不动，不能挤出 0 帧的碎片。"""
        lines = [line(TWO_CUE_TEXT, start=0, end=10)]

        result, changed = reflow_lines(lines, 30)

        assert changed is False
        assert result is lines

    def test_帧率高时最短帧数跟着变大(self):
        text = TWO_CUE_TEXT
        # 两段：30fps 至少 12 帧；60fps 至少 24 帧
        at_30, changed_30 = reflow_lines([line(text, start=0, end=20)], 30)
        at_60, changed_60 = reflow_lines([line(text, start=0, end=20)], 60)

        assert changed_30 is True
        assert changed_60 is False
        assert len(at_30) == 2
        assert len(at_60) == 1

    def test_空列表(self):
        empty: list[dict] = []

        result, changed = reflow_lines(empty, 30)

        assert changed is False
        assert result is empty

    def test_空文本不动(self):
        lines = [line("")]

        result, changed = reflow_lines(lines, 30)

        assert changed is False
        assert result is lines
