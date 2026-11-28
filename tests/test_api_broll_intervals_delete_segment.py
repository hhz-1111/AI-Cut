"""删除一段空镜时，只有这段自己的字幕该消失，其他段必须原样保留。

用户 2026-11-28 报的线上 bug（字幕跟随已关闭）：
「只要我一删除空镜，其他段的字幕也会跟着一起删除」。
根因在 `_clamped_lines`：字幕跨在相邻两段空镜的接缝上时，旧代码只取"第一个
重叠的区间"，夹完不足 10 帧就当残句丢掉，后面那段更长的重叠根本不看。
这里从真实 HTTP 接口（broll-intervals）一路验到落盘时间轴。
"""

from test_api_broll_intervals import (
    app_of,
    interval,
    old_broll,
    post_intervals,
    saved_timeline,
    subtitle_line,
    timeline_with,
    write_materials,
)

MATERIAL = "普拉提/利益点/m1"
DURATION = 600
#: 四段首尾相接的空镜；中间 200–300 是要删掉的那段
BROLLS = [(0, 100), (100, 200), (200, 300), (300, 400)]
KEPT = [(0, 100), (100, 200), (300, 400)]
#: 每条都对着用户工程里的一类行：跨接缝、保留段内、被删段内、跨被删段边界
LINES = [
    (80, 120, "跨接缝A"),
    (150, 180, "保留段B"),
    (220, 260, "被删段C"),
    (190, 210, "跨界D"),
    (320, 360, "保留段E"),
]


def _timeline() -> dict:
    return timeline_with([old_broll(start, end) for start, end in BROLLS],
                         lines=[subtitle_line(start, end, text)
                                for start, end, text in LINES],
                         duration=DURATION)


def _setup(tmp_path):
    client, record = app_of(tmp_path, _timeline())
    write_materials(tmp_path / "library", MATERIAL)
    return client, record


def _intervals(ranges) -> list[dict]:
    return [interval(start, end, MATERIAL) for start, end in ranges]


def _assert_other_segments_intact(lines: list[dict]) -> None:
    by_text = {row["text"]: row for row in lines}
    assert [row["text"] for row in lines] == ["跨接缝A", "保留段B", "跨界D", "保留段E"]
    assert [row["id"] for row in lines] == ["se_80", "se_150", "se_190", "se_320"]
    assert (by_text["跨接缝A"]["start_frame"], by_text["跨接缝A"]["end_frame"]) == (80, 120)
    assert (by_text["保留段B"]["start_frame"], by_text["保留段B"]["end_frame"]) == (150, 180)
    assert (by_text["保留段E"]["start_frame"], by_text["保留段E"]["end_frame"]) == (320, 360)
    # 跨被删段边界的行只夹到保留侧，文字和 id 不动
    assert by_text["跨界D"]["id"] == "se_190"
    assert (by_text["跨界D"]["start_frame"], by_text["跨界D"]["end_frame"]) == (190, 200)
    assert "被删段C" not in by_text


class TestDeleteSegment:
    def test_retime_字幕跟随关闭_只删被删段的行(self, tmp_path):
        client, record = _setup(tmp_path)

        response = post_intervals(client, record, _intervals(KEPT), mode="retime")

        assert response.status_code == 200, response.text
        _assert_other_segments_intact(
            saved_timeline(client, record)["subtitles"]["lines"])

    def test_follow_字幕跟随开启_只删被删段的行(self, tmp_path):
        client, record = _setup(tmp_path)

        response = post_intervals(client, record, _intervals(KEPT), mode="follow")

        assert response.status_code == 200, response.text
        _assert_other_segments_intact(
            saved_timeline(client, record)["subtitles"]["lines"])

    def test_删全片唯一一段_所有带字幕的行都跟着回原片(self, tmp_path):
        """空列表 = 全部恢复原片：字幕清空（画面全是原片，原片自带字幕还在）。"""
        client, record = _setup(tmp_path)

        response = post_intervals(client, record, [], mode="retime")

        assert response.status_code == 200, response.text
        assert saved_timeline(client, record)["subtitles"]["lines"] == []
