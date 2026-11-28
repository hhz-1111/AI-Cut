"""空镜检测的规则测试（不跑 ffmpeg、不调 AI）。

盯的是**流程规则**：滞回、最小时长、片头保护、区间合并。
这些跟"判定得准不准"是两件事 —— 判定交给模型，规则必须自己是对的。

测试里的镜头都是 200 帧量级（约 6.7 秒）。2026-11-14 起片头保护默认关掉
（HEAD_FRAMES=0，从第 0 帧就参与检测），所以开头的小镜头也能直接拿来测。
"""

import pytest

from server.domain.video import DetectionConfig, Shot, detect_brolls


def shots(*spans: tuple[int, int]) -> list[Shot]:
    return [Shot(start_frame=start, end_frame=end) for start, end in spans]


def spans(result) -> list[tuple[int, int]]:
    return [(item.start_frame, item.end_frame) for item in result]


def test_一段空镜就是一个区间():
    result = detect_brolls(shots((0, 200), (200, 400)), [0.1, 0.95], ["口播", "演示画面"])

    assert spans(result) == [(200, 400)]


def test_连着几段空镜合成一段():
    """中间没有口播就必须合成一段 —— 拆成三张卡片让用户点三次是折磨。"""
    result = detect_brolls(
        shots((0, 200), (200, 400), (400, 600), (600, 800)),
        [0.1, 0.9, 0.9, 0.1], ["", "a", "b", ""])

    assert spans(result) == [(200, 600)]
    assert result[0].shots == 2


def test_口播把空镜切成两段():
    result = detect_brolls(shots((200, 400), (400, 600), (600, 800)),
                           [0.9, 0.1, 0.9], ["a", "", "b"])

    assert spans(result) == [(200, 400), (600, 800)]


def test_置信度取区间内最低的():
    """整段的说服力由最弱的一环决定，取平均会虚高。"""
    result = detect_brolls(shots((200, 400), (400, 600)), [0.9, 0.7], ["a", "b"])

    assert result[0].confidence == 0.7


def test_理由会去重():
    """同一段里几个镜头常常给出一模一样的理由，界面上重复显示很蠢。"""
    result = detect_brolls(shots((200, 400), (400, 600), (600, 800)),
                           [0.9, 0.9, 0.9], ["动作演示", "动作演示", "动作演示"])

    assert result[0].reasons == ["动作演示"]


class TestHysteresis:
    """双阈值滞回：拿不准的时候保持原状态，避免边界抖动。"""

    def test_高置信度进入空镜态(self):
        assert len(detect_brolls(shots((200, 400)), [0.95], ["a"])) == 1

    def test_低置信度是口播(self):
        assert detect_brolls(shots((200, 400)), [0.1], ["a"]) == []

    def test_拿不准时跟着上一段走_上一段是空镜(self):
        """0.5 夹在两个阈值之间 → 保持空镜态，别把区间切断。"""
        result = detect_brolls(shots((200, 400), (400, 600)), [0.95, 0.5], ["a", "?"])

        assert spans(result) == [(200, 600)]

    def test_拿不准时跟着上一段走_上一段是口播(self):
        assert detect_brolls(shots((200, 400), (400, 600)), [0.1, 0.5], ["a", "?"]) == []

    def test_第一个镜头拿不准按口播处理(self):
        """保守：宁可不换，也别一上来就把开头当空镜换掉。"""
        result = detect_brolls(shots((200, 400), (400, 600)), [0.5, 0.95], ["?", "a"])

        assert spans(result) == [(400, 600)]


class TestFilters:
    def test_太短的候选丢掉(self):
        """一闪而过的画面不值得剪。"""
        result = detect_brolls(shots((0, 6)), [0.95], ["a"],
                               DetectionConfig(head_frames=0))

        assert result == []

    def test_够长就保留(self):
        result = detect_brolls(shots((0, 40)), [0.95], ["a"],
                               DetectionConfig(head_frames=0))

        assert len(result) == 1

    def test_整段落在片头保护期里就丢掉(self):
        """开头可能是 Logo 或者人物介绍，不该被当成空镜换掉。"""
        result = detect_brolls(shots((0, 200)), [0.95], ["a"],
                               DetectionConfig(head_frames=250))

        assert result == []

    def test_跨过片头保护期的保留(self):
        result = detect_brolls(shots((0, 400)), [0.95], ["a"],
                               DetectionConfig(head_frames=250))

        assert len(result) == 1

    def test_保护期可以关掉(self):
        result = detect_brolls(shots((0, 200)), [0.95], ["a"],
                               DetectionConfig(head_frames=0))

        assert len(result) == 1


def test_镜头数和判定数对不上要报错():
    """对不上说明调用方写错了，静默错位会让建议区间全偏。"""
    with pytest.raises(ValueError) as err:
        detect_brolls(shots((0, 200), (200, 400)), [0.95], ["a"])

    assert "对不上" in str(err.value)


def test_判定全是否就一个区间都没有():
    assert detect_brolls(shots((0, 200), (200, 400), (400, 600)),
                         [0.1, 0.1, 0.1], ["", "", ""]) == []
