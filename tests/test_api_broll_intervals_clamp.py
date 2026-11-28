"""P0-A clamp 接口级回归：区间写回不再自动生成字幕（真实路由 + 落盘）。

对应前端 2026-11-28 起的行为：拖边界/整段移动/删除/保留统一传 `subtitles_mode="clamp"`。
这里用 4 段首尾相接的空镜 + 跨接缝/跨被删边界/区间外手建的字幕行，走真实 HTTP 接口：
  · 拉长：**不新增字幕行**（而且根本不读源片文案）；
  · 删除中间段：只删被删段自己的行，其他段/跨接缝/区间外行原样；
  · 整链移动：字幕跟着平移。
"""

import pytest

from server.api import apply_subtitles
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


def _lines_of(client, record) -> list[dict]:
    return saved_timeline(client, record)["subtitles"]["lines"]


def _by_id(lines: list[dict]) -> dict:
    return {row["id"]: (row["start_frame"], row["end_frame"], row["text"])
            for row in lines}


@pytest.fixture(autouse=True)
def _不许读文案(monkeypatch):
    """clamp 一旦去读源片文案就会 fail：它的语义是"不生成"（和前端契约一致）。"""
    monkeypatch.setattr(apply_subtitles, "script_of_source",
                        lambda *args, **kwargs: pytest.fail("clamp 不该读源片文案"))


class TestClampStretch:
    def test_拉长盖住新原片段_不生成新字幕行(self, tmp_path):
        client, record = _setup(tmp_path)
        before = _by_id(_lines_of(client, record))

        response = post_intervals(
            client, record,
            _intervals([(0, 100), (100, 200), (200, 300), (300, 500)]),   # 拉长最后一段
            mode="clamp")

        assert response.status_code == 200, response.text
        assert _by_id(_lines_of(client, record)) == before


class TestClampDelete:
    def test_删中间段_只删被删段自己的行(self, tmp_path):
        client, record = _setup(tmp_path)

        response = post_intervals(
            client, record,
            _intervals([(0, 100), (100, 200), (300, 400)]),   # 删 200–300
            mode="clamp")

        assert response.status_code == 200, response.text
        lines = _lines_of(client, record)
        by_id = _by_id(lines)
        assert [row["id"] for row in lines] == [
            "se_80", "se_150", "se_190", "se_320", "se_500"]
        assert by_id["se_80"] == (80, 120, "跨接缝A")
        assert by_id["se_150"] == (150, 180, "保留段B")
        # 跨被删段边界的行只夹到保留侧
        assert by_id["se_190"] == (190, 200, "跨界D")
        assert by_id["se_320"] == (320, 360, "保留段E")
        # 区间外手建的行原样保留（BUG-2 口径）
        assert by_id["se_500"] == (500, 540, "区间外手建")
        assert "被删段C" not in {row["text"] for row in lines}


class TestClampMove:
    def test_整条空镜链移动_字幕跟着平移(self, tmp_path):
        timeline = timeline_with(
            [old_broll(0, 100), old_broll(100, 200), old_broll(200, 300)],
            lines=[subtitle_line(80, 120, "A"),
                   subtitle_line(150, 180, "B"),
                   subtitle_line(220, 260, "C")],
            duration=DURATION)
        client, record = app_of(tmp_path, timeline)
        write_materials(tmp_path / "library", MATERIAL)

        response = post_intervals(
            client, record,
            _intervals([(300, 400), (400, 500), (500, 600)]),   # 整链 +300
            mode="clamp")

        assert response.status_code == 200, response.text
        spans = [(row["id"], row["start_frame"], row["end_frame"])
                 for row in _lines_of(client, record)]
        assert spans == [("se_80", 380, 420), ("se_150", 450, 480),
                         ("se_220", 520, 560)]
