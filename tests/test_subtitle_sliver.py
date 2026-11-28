"""空镜边界处的字幕残句：夹到区间后只剩一两帧的必须丢掉。

用户实测的坏样子：`se_16 1033-1034 那不管你现在` —— 空镜结尾闪 1 帧小字块，
正文其实在下一段口播画面上（原片自己会显示）。这里用真实数字守住。
"""

from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import (
    MIN_CLAMPED_FRAMES,
    retime_lines,
    subtitle_lines,
)


def script_with_lines(*rows: tuple[int, int, str]) -> VideoScript:
    return VideoScript(asset_id="v", captions=tuple(
        Caption(start, end, text) for start, end, text in rows))


def test_跨边界只剩两帧的字幕行被丢掉():
    # 原片字幕 768-812，替换区间到 770：夹进去只剩 2 帧，应丢掉
    lines = retime_lines([{"start_frame": 768, "end_frame": 812,
                           "text": "更不会伤我们的关节"}],
                         [(713, 770)], script_with_lines(), fps=25)
    assert all(row["end_frame"] - row["start_frame"] >= MIN_CLAMPED_FRAMES
               for row in lines)
    assert not any(row["start_frame"] == 768 and row["end_frame"] == 770
                   for row in lines)


def test_结尾一帧的残句不会生成():
    # 区间 946-1034，字幕 1033-1100：夹进来只剩 1 帧，不能烧
    lines = subtitle_lines(script_with_lines((1033, 1100, "那不管你现在")),
                           [(946, 1034)], fps=25)
    assert lines == []


def test_完整落在区间里的字幕不动():
    lines = subtitle_lines(script_with_lines((760, 800, "更不会伤我们的关节")),
                           [(713, 812)], fps=25)
    assert [row["text"] for row in lines] == ["更不会伤我们的关节"]
    assert lines[0]["start_frame"] == 760
    assert lines[0]["end_frame"] >= 800


def test_夹紧后仍有十帧以上的保留():
    # 区间 713-770，字幕 760-800：夹进来 760-770 = 10 帧，正好够，保留
    lines = retime_lines([{"start_frame": 760, "end_frame": 800,
                           "text": "完整一句"}],
                         [(713, 770)], script_with_lines(), fps=25)
    kept = [row for row in lines if row["text"] == "完整一句"]
    assert kept and kept[0]["end_frame"] - kept[0]["start_frame"] >= MIN_CLAMPED_FRAMES


def test_少于十帧的残句丢掉():
    # 区间 713-770，字幕 762-800：夹进来 762-770 = 8 帧，不够，丢掉
    lines = retime_lines([{"start_frame": 762, "end_frame": 800,
                           "text": "下一句的前半截"}],
                         [(713, 770)], script_with_lines(), fps=25)
    assert not any(row["text"] == "下一句的前半截" for row in lines)
