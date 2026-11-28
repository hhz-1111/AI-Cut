"""把"一次上屏"还原成"句子"：先合并同文/近似同文，再让模型按语义分组。

为什么需要句子层：空镜块内部要切成 2~3 条素材片，**切点只能落在句子边界上**，
否则一句话会被两条素材各播一半。一次上屏（Caption）只是"屏幕上换了一次字"，
它不是句子 —— 「今天我们来练习」+「一个非常重要的动作」可能才是一句。

模型**只回"哪几条上屏属于同一句"的下标**，不下发文字内容：
分组结果在结构上就不可能改字，比"让它重写一遍再逐字校验"更硬。

模型失败/没 key 时回退到最保守的口径：**一条上屏就是一条句子**。
这只让素材片的切点变碎（退回旧的按行切分），不会切碎句子里的字。
"""

from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .script import JOINER, Caption

#: 相邻两条上屏相似度到这个程度、而且中间没有空档，就当成同一句的 OCR 伪影。
#: 实测例子：「搬至搬到了您的手机机上」/「搬到了您的手机上」→ 0.90。
NEAR_SAME_RATIO = 0.80


@dataclass(frozen=True)
class Sentence:
    """一句口播：由 1~N 次上屏组成，覆盖 [start_frame, end_frame)。"""

    start_frame: int
    end_frame: int
    lines: list[Caption] = field(default_factory=list)

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame

    @property
    def text(self) -> str:
        return JOINER.join(line.text for line in self.lines if line.text)


def group_sentences(captions, fps=30, grouper=None) -> list[Sentence]:
    """上屏字幕 → 句子。顺序按时间，句子之间不重叠、不留空档（相接）。

    grouper 是 `grouper(texts) -> [[1], [2, 3], ...]`（1 起、按序、每条恰好一次）；
    不给或结果不合法就回退"一条上屏一句"。
    """
    lines = [line for line in merge_near_same(captions) if line.text]
    if not lines:
        return []
    groups = _model_groups(lines, grouper)
    if groups is None:
        return [_sentence_of(lines, [index]) for index in range(len(lines))]
    return [_sentence_of(lines, group) for group in groups]


def merge_near_same(captions) -> list[Caption]:
    """合并首尾相接的重复上屏：同文，或相似度 ≥0.8 的近似同文。

    原片字幕淡入淡出/动画会让检测器把同一条字报成两三段，OCR 也都读到；
    不合并，成片里同一句会紧贴着烧两遍。隔了空档的不合并 —— 那是真的又说了一遍。
    没有字的段原样保留（它们标记"那阵子屏幕上没字幕"，下游靠它保持时间轴对齐）。
    """
    merged: list[Caption] = []
    for caption in _usable(captions):
        previous = merged[-1] if merged else None
        if previous is not None and _same_run(previous, caption):
            merged[-1] = Caption(start_frame=previous.start_frame,
                                 end_frame=max(previous.end_frame, caption.end_frame),
                                 text=_merged_text(previous.text, caption.text))
            continue
        merged.append(caption)
    return merged


def similarity(first: str, second: str) -> float:
    """两段文字有多像（0~1）。去掉首尾空白后按字符序列比。"""
    one, two = str(first or "").strip(), str(second or "").strip()
    if not one or not two:
        return 0.0
    if one == two:
        return 1.0
    return SequenceMatcher(None, one, two).ratio()


def _usable(captions) -> list[Caption]:
    """按时间排好的有效段（没字的也留着，下游靠它保持时间轴对齐）。"""
    rows = [Caption(start_frame=int(item.start_frame), end_frame=int(item.end_frame),
                    text=str(item.text or "").strip())
            for item in captions
            if isinstance(item, Caption) and item.end_frame > item.start_frame]
    return sorted(rows, key=lambda row: row.start_frame)


def _same_run(first: Caption, second: Caption) -> bool:
    """是不是同一条上屏被报了两次：中间不能有空档、两边都得有字。"""
    if not first.text or not second.text:
        return False
    if second.start_frame > first.end_frame:
        return False
    if first.text == second.text:
        return True
    return similarity(first.text, second.text) >= NEAR_SAME_RATIO


def _merged_text(first: str, second: str) -> str:
    """取更完整的那一段。

    两段互相包含就取包含的那条；都不包含时取**后**出现的 —— 前一条常是动画半截
    （「没有难度」），后一条才是动画播完的整句；反过来的话（后一条是被截断的）
    会被"后段是前段的一部分"那条分支挡住。
    """
    one, two = str(first or "").strip(), str(second or "").strip()
    if not one or not two:
        return one or two
    if one in two:
        return two
    if two in one:
        return one
    return two


def _model_groups(lines: list[Caption], grouper) -> list[list[int]] | None:
    """问模型分组；没给/抛错/结果不合法都返回 None（调用方回退）。"""
    if grouper is None:
        return None
    texts = [line.text for line in lines]
    try:
        raw = grouper(texts)
    except Exception:  # noqa: BLE001 —— 分组只是锦上添花，失败不能拖垮配镜
        return None
    return valid_groups(raw, len(lines))


def valid_groups(raw, count: int) -> list[list[int]] | None:
    """校验 1..count 每条**恰好出现一次**、而且组内按下标递增。

    「恰好一次」是关键：模型漏一条/重复一条，分出来的句子就会丢字或重字。
    返回值是 0 起的下标；不合法返回 None。
    """
    if not isinstance(raw, (list, tuple)) or not raw:
        return None
    flat: list[int] = []
    groups: list[list[int]] = []
    for group in raw:
        if not isinstance(group, (list, tuple)) or not group:
            return None
        members: list[int] = []
        for value in group:
            if isinstance(value, bool) or not isinstance(value, int):
                return None
            members.append(value)
        if members != sorted(set(members)):
            return None
        groups.append(members)
        flat += members
    if flat != list(range(1, count + 1)):
        return None
    return [[value - 1 for value in group] for group in groups]


def _sentence_of(lines: list[Caption], indexes: list[int]) -> Sentence:
    chosen = [lines[index] for index in indexes]
    return Sentence(start_frame=chosen[0].start_frame,
                    end_frame=chosen[-1].end_frame, lines=chosen)
