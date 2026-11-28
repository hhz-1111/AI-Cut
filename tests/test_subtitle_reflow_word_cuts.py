"""词边界提示：前端 Intl.Segmenter 把中文词边界告诉我们，避免把词拆开。

"僵硬"被切成"僵"/"硬"是 UI 实测出现过的问题：后端没有中文分词依赖，
所以让浏览器把词边界传进来，后端只把它当"优先断点"，不做强约束。
"""

from server.domain.video.subtitle_reflow import (
    _break_score,
    reflow_lines,
    split_text_to_cues,
)

TEXT = "每天坐在办公室里腰和肩颈越来越僵硬其实只要每天坚持拉伸就能缓解酸痛"
# 前端会按 每天/坐在/办公室/里/腰/和/肩颈/越来越/僵硬/其实/只要/每天/坚持/拉伸/就能/缓解/酸痛 分词，
# 下面是各词开头在 TEXT 里的字符下标（0 < idx < len）。
WORD_CUTS = [2, 4, 7, 8, 9, 10, 12, 15, 17, 19, 21, 23, 25, 27, 29, 31]


def line(text: str = TEXT, start: int = 0, end: int = 340, line_id: str = "se_1"):
    return {"id": line_id, "start_frame": start, "end_frame": end, "text": text}


def texts_of(lines: list[dict]) -> str:
    return "".join(item["text"] for item in lines)


class TestWordCutHint:
    def test_有提示时不把僵硬拆开(self):
        result, changed = reflow_lines([line()], 30, [WORD_CUTS])

        assert changed is True
        assert texts_of(result) == TEXT
        assert any("僵硬" in item["text"] for item in result)
        assert not any(item["text"].endswith("僵") for item in result)

    def test_没有提示时会拆开词_证明提示有用(self):
        """这是修复前的行为，保留下来当对照：提示缺了就会在 16 格处硬切。"""
        result, _changed = reflow_lines([line()], 30)

        assert any(item["text"].endswith("僵") for item in result)

    def test_分句函数直接吃提示(self):
        cues = split_text_to_cues(TEXT, WORD_CUTS)

        assert "".join(cues) == TEXT
        assert not any(cue.endswith("僵") for cue in cues)


class TestPriority:
    def test_断点优先级从高到低(self):
        text = "甲。乙，丙丁 戊"
        # 位置 2=句末后，4=逗号后，6=词边界提示，7=空格后，5=普通字之间
        assert _break_score(text, 2, set()) == 4
        assert _break_score(text, 4, set()) == 3
        assert _break_score(text, 6, {6}) == 2
        assert _break_score(text, 7, {6}) == 1
        assert _break_score(text, 5, {6}) == 0

    def test_提示不会越过句末标点(self):
        text = "一二三四五。六七僵硬八九十零一二三"

        result, _changed = reflow_lines([line(text, end=340)], 30, [[8]])

        assert result[0]["text"] == "一二三四五。"

    def test_提示优先于空格(self):
        text = "action one action two action three action four"

        hinted, _changed = reflow_lines([line(text, end=340)], 30, [[18]])

        # 第 18 个字符是第三个词之后（Intl.Segmenter 的词边界），比空格优先
        assert hinted[0]["text"] == text[:18]

    def test_没有提示时还是按空格断(self):
        text = "action one action two action three action four"

        result, _changed = reflow_lines([line(text, end=340)], 30)

        assert result[0]["text"].endswith(" ")


class TestDirtyHints:
    def test_非法提示值被忽略(self):
        dirty = [-1, 0, len(TEXT), 15.5, "15", True, None, 15]

        result, _changed = reflow_lines([line()], 30, [dirty])
        clean, _changed = reflow_lines([line()], 30, [[15]])

        assert result == clean

    def test_不传_空列表_坏结构都跟以前一样(self):
        baseline, _changed = reflow_lines([line()], 30)

        for word_cuts in (None, [], [[]], [["x"]], [[15.5]], ["abc"], [[], []]):
            result, _changed = reflow_lines([line()], 30, word_cuts)
            assert result == baseline, f"word_cuts={word_cuts!r} 不该改变结果"

    def test_提示条数不够时后面的行照旧(self):
        short = line("短句", start=0, end=30, line_id="a")
        long_line = line(TEXT, start=30, end=370, line_id="b")

        result, changed = reflow_lines([short, long_line], 30, [WORD_CUTS])

        assert changed is True
        assert result[0] is short
        # 第二行没有提示，按老规则在 16 格处硬切（会拆开"僵"）
        assert any(item["text"].endswith("僵") for item in result)

    def test_越界下标被忽略(self):
        """len(text) 和负数都不是合法切点，只有窗口内合法的那些生效。"""
        result, _changed = reflow_lines([line()], 30, [[len(TEXT), -5, 15]])

        assert not any(item["text"].endswith("僵") for item in result)
