"""读屏幕字幕：每条上屏读它的几帧、取稳定帧；并发但结果按条序拼回。

守住 2026-11-14 的两条改动：
  · 一条字幕发它自己的 2~3 帧（动画稳定段），不再把 3 条不同字幕塞一批
    （那样模型会把相邻两条串成这样「搬至搬到了您的手机机上」）；
  · 几帧读出来不一致时取稳定的那份：多数一致用多数，全不一样用最后一张。

守住 2026-11-20 的合并不事故（用户验收真实片子抓出来的）：
  · 709-720 画面上没有大字幕，模型幻觉出「动作极简单」；720-751 真字幕是
    「动作轻柔简单」。合并不许拼成「动作极简单，动作轻柔简单」——
    前段不是后段前缀/子串时**丢弃前段、只留后段**。
"""

import json
import threading
import time
from fractions import Fraction
from types import SimpleNamespace

from server.domain.video.script import Caption
from server.infra.video import script_reader
from server.infra.video.vision import VisionUnavailable

INFO = SimpleNamespace(fps=Fraction(30, 1), frame_count=900)

#: 每条字幕的内容都不同（真实片子就是这样）。用同一句套不同数字的话，
#: 相似度会超过"近似同文"阈值而被合并 —— 那是测试数据造出来的假象。
PHRASES = ("今天我们来练习", "一个非常重要的动作", "大家跟我一起做",
           "先感受一下腰腹", "然后慢慢起来", "不要憋气保持呼吸",
           "再来一次试试", "注意肩膀别耸", "最后停住三秒", "好结束放松",
           "做不到也别急", "跟着我的节奏来")


def fake_captions(monkeypatch, count: int) -> list[tuple[int, int]]:
    """不碰 ffmpeg：假装字幕每 30 帧换一次，抽帧给个假字节。"""
    intervals = [(index * 30, index * 30 + 30) for index in range(count)]
    monkeypatch.setattr(script_reader, "probe", lambda video: INFO)
    monkeypatch.setattr(script_reader, "caption_intervals",
                        lambda video, start=0, end=0: intervals)
    monkeypatch.setattr(script_reader, "extract_frames",
                        lambda video, frames, **kwargs: [b"frame"] * len(frames))
    return intervals


def answer_by_interval(intervals, calls: list | None = None):
    """按"这一帧落在哪条字幕里"回答 —— 同一条的几帧答案相同。"""

    def read(frames, times):
        if calls is not None:
            calls.append((len(frames), list(times)))
        return [{"n": index + 1, "text": _text_at(intervals, round(sec * 30))}
                for index, sec in enumerate(times)]

    return read


def _text_at(intervals, frame: int) -> str:
    for index, (start, end) in enumerate(intervals):
        if start <= frame < end:
            return PHRASES[index % len(PHRASES)]
    return ""


def _expected(intervals) -> list[str]:
    return [PHRASES[index % len(PHRASES)] for index in range(len(intervals))]


def test_一条字幕一次请求_只发它自己的帧(monkeypatch):
    intervals = fake_captions(monkeypatch, 3)
    calls: list = []

    captions = script_reader.read_captions("v.mp4", reader=answer_by_interval(intervals, calls))

    assert [caption.start_frame for caption in captions] == [a for a, _ in intervals]
    assert [caption.text for caption in captions] == _expected(intervals)
    # 每条字幕一次请求；一次只发这一条的 3 帧，且帧都落在这条字幕里
    assert len(calls) == len(intervals)
    for (count, times), (start, end) in zip(calls, intervals):
        assert count == 3
        assert all(start <= round(sec * 30) < end for sec in times)


def test_结果按条序拼回且真的并发(monkeypatch):
    intervals = fake_captions(monkeypatch, 9)
    threads: list[str] = []

    def reader(frames, times):
        threads.append(threading.current_thread().name)
        time.sleep(0.02)
        return [{"n": index + 1, "text": _text_at(intervals, round(sec * 30))}
                for index, sec in enumerate(times)]

    captions = script_reader.read_captions("v.mp4", reader=reader)

    assert [caption.text for caption in captions] == _expected(intervals)
    assert len(set(threads)) > 1, "应该真的开了多个线程同时问"


def test_单条失败只丢那条(monkeypatch):
    """模型偶尔抽风不该让整条片子白读：坏的那条补空字幕，别的条照常。"""
    intervals = fake_captions(monkeypatch, 4)
    broken = 2

    def reader(frames, times):
        if any(intervals[broken][0] <= round(sec * 30) < intervals[broken][1]
               for sec in times):
            raise VisionUnavailable("模型服务连续失败")
        return answer_by_interval(intervals)(frames, times)

    captions = script_reader.read_captions("v.mp4", reader=reader)

    expected = _expected(intervals)
    expected[broken] = ""
    assert len(captions) == 4
    assert [caption.text for caption in captions] == expected


def test_没字幕就不抽帧也不问模型(monkeypatch):
    fake_captions(monkeypatch, 0)
    asked: list[int] = []
    monkeypatch.setattr(script_reader, "extract_frames",
                        lambda video, frames, **kwargs: asked.append(1))

    assert script_reader.read_captions("v.mp4", reader=answer_by_interval([])) == []
    assert asked == []


def test_几帧读出来不一致取多数一致的(monkeypatch):
    """第一帧动画还没播完只读到半截，后两帧完整 → 取完整那句。"""
    fake_captions(monkeypatch, 1)
    per_frame = ["半截", "完整的一句", "完整的一句"]

    def reader(frames, times):
        return [{"n": index + 1, "text": text}
                for index, text in enumerate(per_frame[:len(times)])]

    captions = script_reader.read_captions("v.mp4", reader=reader)

    assert [caption.text for caption in captions] == ["完整的一句"]


def test_几帧全不一样取最后一张(monkeypatch):
    """动画越往后越完整，全不一致时用最后一帧的字。"""
    fake_captions(monkeypatch, 1)
    per_frame = ["没", "没有难度", "没有复杂的动作"]

    def reader(frames, times):
        return [{"n": index + 1, "text": text}
                for index, text in enumerate(per_frame[:len(times)])]

    captions = script_reader.read_captions("v.mp4", reader=reader)

    assert [caption.text for caption in captions] == ["没有复杂的动作"]


def test_首尾相接的同一句合并成一条():
    """切换检测多报一个点、OCR 两次读到同一句时，不能出两条重复字幕。"""
    captions = [
        Caption(0, 10, "第一句"),
        Caption(10, 20, "第一句"),
        Caption(30, 40, "第一句"),   # 中间空档：真的说了两遍，不能合并
        Caption(40, 50, "第二句"),
    ]
    merged = script_reader.merge_same_text(captions)
    assert [(row.start_frame, row.end_frame) for row in merged] == [
        (0, 20), (30, 40), (40, 50)]
    assert [row.text for row in merged] == ["第一句", "第一句", "第二句"]


def test_空字幕段幻觉的字不会被拼进真字幕():
    """2026-11-20 真实案例（项目 prj_989156fefb24，源片「上传/1」）：

    709-720 画面上没有大字幕，模型却幻觉出「动作极简单」；720-751 真字幕是
    「动作轻柔简单」。合并后必须只剩后段那句完整字幕，起点提前到 709。
    """
    merged = script_reader.merge_animated_text([
        Caption(709, 720, "动作极简单"),
        Caption(720, 751, "动作轻柔简单"),
    ])

    assert [(row.start_frame, row.end_frame) for row in merged] == [(709, 751)]
    assert [row.text for row in merged] == ["动作轻柔简单"]


def test_前缀动画仍并回整句():
    """前段真的是后段前缀（动画只显示前几个字）：保留后段整句，起点提前。"""
    merged = script_reader.merge_animated_text([
        Caption(0, 11, "没有难"),
        Caption(11, 40, "没有难度"),
    ])

    assert [(row.start_frame, row.end_frame) for row in merged] == [(0, 40)]
    assert [row.text for row in merged] == ["没有难度"]


def test_两行动画半截也只留后段整句():
    """后段是完整两行字幕时同样只留后段，不能把前段塞进第一行。"""
    merged = script_reader.merge_animated_text([
        Caption(0, 11, "没有难度"),
        Caption(11, 40, "没有复杂\n高难度的动作"),
    ])

    assert [(row.start_frame, row.end_frame) for row in merged] == [(0, 40)]
    assert [row.text for row in merged] == ["没有复杂\n高难度的动作"]


def test_不相关短句不会被吃掉():
    """只是短、跟后段不共享开头，就还是两条 —— 不能为了修幻觉把真短句也吞了。"""
    merged = script_reader.merge_animated_text([
        Caption(0, 11, "现在"),
        Caption(11, 40, "轻松练出好身材"),
    ])

    assert [row.text for row in merged] == ["现在", "轻松练出好身材"]


def test_旧版本缓存整份作废(tmp_path):
    """合并逻辑改了，旧版本里拼错的文案（如「动作极简单，动作轻柔简单」）不能复用。"""
    path = tmp_path / "video_scripts.json"
    old_version = int(script_reader.CACHE_VERSION) - 1
    path.write_text(json.dumps({"version": str(old_version), "items": {}}),
                    encoding="utf-8")

    assert script_reader.load_scripts(path) == {}
