"""P2：区间写回 fixed 模式**完全不碰字幕**（T24 前端从 clamp 切到 fixed 的后端保障）。

场景（全部走真实 `/broll-intervals` 接口 + 落盘时间轴）：
  · 保留原片（少传一段）→ 恢复替换（补回这段）：字幕行时间/文字/id 必须逐字节不变；
  · 缩短 → 拉长：同理；
  · 删除区间后：字幕数据仍在（只是可见性不烧），恢复后重新可见；
  · 不再传 subtitles_restore 也成立（新前端不再带方言快照）。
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
from server.domain.render.subtitle_visibility import visible_raw_lines
from server.domain.timeline import Timeline

MATERIAL = "普拉提/利益点/m1"
DURATION = 600
BROLLS = [(0, 100), (100, 200), (200, 300), (300, 400)]
LINES = [
    (80, 120, "跨接缝A"),
    (150, 180, "保留段B"),
    (220, 260, "被删段C"),
    (190, 210, "跨界D"),
    (320, 360, "保留段E"),
    (500, 540, "区间外手建"),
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


def _lines(client, record) -> list[dict]:
    return saved_timeline(client, record)["subtitles"]["lines"]


def _fixed(client, record, ranges):
    """每次写回都取最新 version（同一用例里会连续写多次）。"""
    version = client.get(f"/api/projects/{record.id}").json()["version"]
    response = post_intervals(client, record, _intervals(ranges),
                              mode="fixed", version=version)
    assert response.status_code == 200, response.text
    return response


class TestKeepAndRestore:
    def test_保留原片再恢复替换_字幕一字节不动(self, tmp_path):
        client, record = _setup(tmp_path)
        before = _lines(client, record)

        # 保留原片 = 这段不放进 intervals；恢复替换 = 再补回来
        _fixed(client, record, [(0, 100), (100, 200), (300, 400)])
        assert _lines(client, record) == before
        _fixed(client, record, BROLLS)
        assert _lines(client, record) == before

    def test_缩短再拉长_字幕时间文字id都不动(self, tmp_path):
        client, record = _setup(tmp_path)
        before = _lines(client, record)

        _fixed(client, record, [(0, 100), (100, 200), (200, 300), (300, 350)])
        assert _lines(client, record) == before
        _fixed(client, record, BROLLS)
        assert _lines(client, record) == before

    def test_整段移动_字幕不跟着平移(self, tmp_path):
        """字幕独立轨：空镜搬走，字幕行原地不动（可见性由 brolls 决定）。"""
        client, record = _setup(tmp_path)
        before = _lines(client, record)

        _fixed(client, record, [(100, 200), (200, 300), (300, 400), (400, 500)])

        assert _lines(client, record) == before


class TestDeleteKeepsData:
    def test_删除区间后字幕数据仍在_只是不可见(self, tmp_path):
        client, record = _setup(tmp_path)
        before = _lines(client, record)

        _fixed(client, record, [(0, 100), (100, 200), (300, 400)])

        after = _lines(client, record)
        assert after == before                      # 数据一个字段都不动
        timeline = Timeline.from_dict(saved_timeline(client, record))
        visible_ids = {str(row["id"]) for row in visible_raw_lines(timeline)}
        assert "se_220" not in visible_ids          # 被删段的行不再烧
        assert {"se_80", "se_150", "se_190", "se_320"} <= visible_ids
        assert "se_500" not in visible_ids          # 区间外手建行本来就不烧

    def test_恢复替换后重新可见(self, tmp_path):
        client, record = _setup(tmp_path)

        _fixed(client, record, [(0, 100), (100, 200), (300, 400)])
        _fixed(client, record, BROLLS)

        timeline = Timeline.from_dict(saved_timeline(client, record))
        visible_ids = {str(row["id"]) for row in visible_raw_lines(timeline)}
        assert "se_220" in visible_ids

    def test_删光所有区间_字幕数据还在_可见性只留整轨口径(self, tmp_path):
        client, record = _setup(tmp_path)
        before = _lines(client, record)

        _fixed(client, record, [])

        assert _lines(client, record) == before
        timeline = Timeline.from_dict(saved_timeline(client, record))
        # 没有 brolls = 纯字幕工程口径：整轨可见（数据还在，之后恢复区间也不用重算）
        assert {str(row["id"]) for row in visible_raw_lines(timeline)} == {
            str(row["id"]) for row in before}
