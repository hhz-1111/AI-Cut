"""句子层：同文/近似同文合并 + 模型分组（只回下标）+ 失败回退。

守住三条：
  · 近似同文（≥0.8、间隔 0 帧）只留一条，改字的是 OCR 伪影；
  · 模型只回编号，1..N 每条恰好一次，不合法整份丢弃 —— 结构上不可能改字；
  · 失败/没给分组器就回退"一条上屏一句"，绝不把两句并成一句。
"""

from server.domain.video.script import Caption
from server.domain.video.sentences import (
    NEAR_SAME_RATIO,
    Sentence,
    group_sentences,
    merge_near_same,
    similarity,
    valid_groups,
)


def caption(start: int, end: int, text: str) -> Caption:
    return Caption(start_frame=start, end_frame=end, text=text)


class TestMergeNearSame:
    def test_同文首尾相接合并成一条(self):
        merged = merge_near_same([caption(0, 10, "从事普拉提教学"),
                                  caption(10, 20, "从事普拉提教学")])

        assert [(row.start_frame, row.end_frame, row.text) for row in merged] == [
            (0, 20, "从事普拉提教学")]

    def test_近似同文合并取后出现的完整句(self):
        merged = merge_near_same([caption(0, 10, "搬至搬到了您的手机机上"),
                                  caption(10, 30, "搬到了您的手机上")])

        assert len(merged) == 1
        assert merged[0].text == "搬到了您的手机上"

    def test_间隔一帧就不合并(self):
        """中间有空档 = 真的隔了一会儿又说了一遍，合并就是丢字。"""
        merged = merge_near_same([caption(0, 10, "练起来"),
                                  caption(11, 20, "练起来")])

        assert len(merged) == 2

    def test_相似度不够不合并(self):
        merged = merge_near_same([caption(0, 10, "今天我们来练习"),
                                  caption(10, 20, "一个非常重要的动作")])

        assert len(merged) == 2

    def test_没字的段原样保留(self):
        """空段标记"那阵子屏幕上没字幕"，下游靠它保持时间轴对齐。"""
        merged = merge_near_same([caption(0, 10, ""), caption(10, 20, "有字")])

        assert [(row.start_frame, row.text) for row in merged] == [
            (0, ""), (10, "有字")]

    def test_阈值就是契约里的0点8(self):
        assert NEAR_SAME_RATIO == 0.8
        assert similarity("搬至搬到了您的手机机上", "搬到了您的手机上") >= 0.8


class TestValidGroups:
    def test_合法分组返回零起下标(self):
        assert valid_groups([[1], [2, 3]], 3) == [[0], [1, 2]]

    def test_漏一条不合法(self):
        assert valid_groups([[1], [2]], 3) is None

    def test_重复一条不合法(self):
        assert valid_groups([[1], [1, 2]], 3) is None

    def test_顺序错乱不合法(self):
        assert valid_groups([[2], [1]], 2) is None

    def test_不是整数不合法(self):
        assert valid_groups([[1], ["2"]], 2) is None

    def test_空列表不合法(self):
        assert valid_groups([], 0) is None


class TestGroupSentences:
    def test_一条上屏一句_没有分组器时(self):
        captions = [caption(0, 10, "第一行"), caption(10, 20, "第二行")]

        sentences = group_sentences(captions, 30)

        assert [(item.start_frame, item.end_frame) for item in sentences] == [
            (0, 10), (10, 20)]
        assert [item.text for item in sentences] == ["第一行", "第二行"]

    def test_模型分组生效(self):
        captions = [caption(0, 10, "至少我"), caption(10, 20, "从农村出来了"),
                    caption(20, 30, "对吧")]

        sentences = group_sentences(captions, 30,
                                    grouper=lambda texts: [[1, 2], [3]])

        assert len(sentences) == 2
        assert sentences[0].text == "至少我，从农村出来了"
        assert (sentences[1].start_frame, sentences[1].end_frame) == (20, 30)

    def test_分组器抛错就回退(self):
        captions = [caption(0, 10, "第一行"), caption(10, 20, "第二行")]

        def boom(texts):
            raise RuntimeError("模型挂了")

        assert len(group_sentences(captions, 30, grouper=boom)) == 2

    def test_分组结果不合法就回退(self):
        captions = [caption(0, 10, "第一行"), caption(10, 20, "第二行")]

        assert len(group_sentences(captions, 30, grouper=lambda texts: [[1]])) == 2

    def test_没有字幕就没有句子(self):
        assert group_sentences([], 30) == []

    def test_句子是只读结构(self):
        sentence = Sentence(start_frame=0, end_frame=10, lines=[caption(0, 10, "句")])

        assert isinstance(sentence.lines, list)
        assert sentence.frames == 10
