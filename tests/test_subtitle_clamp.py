"""P0-A clamp 写回模式：区间编辑只夹紧/平移/删被删段的行，**不生成新行**。

clamp = follow 的"不读源片文案"版本（前端 2026-11-28 起拖/移/删/保留固定传它）。
这里盯四件事：
  1. 拉长/移动不会按文案冒出字幕块；
  2. 缩短只夹紧、不删文字；
  3. 删中间段只删被删段自己的行（跨接缝行、区间外手建行、其他段都原样）；
  4. clamp 根本不读源片文案（没缓存也不会退化出别的行为）。
"""

from types import SimpleNamespace

import pytest

from server.api import apply_subtitles
from server.api.schemas_intervals import SaveBrollIntervalsRequest
from server.domain.video.subtitle_plan import MODE_CLAMP


def _line(line_id: str, start: int, end: int, text: str) -> dict:
    return {"id": line_id, "start_frame": start, "end_frame": end, "text": text}


def _timeline(lines: list[dict], *, digital: bool = False) -> SimpleNamespace:
    return SimpleNamespace(subtitles={"enabled": True, "lines": lines},
                           is_digital_human=digital,
                           base={"asset_id": "sample_v01"}, fps=30)


def _ranges(*spans: tuple[int, int]) -> list[tuple[int, int]]:
    return list(spans)


@pytest.fixture(autouse=True)
def _不许读文案(monkeypatch):
    """clamp 一旦去读源片文案就会 fail：它的语义是"不生成"。"""
    monkeypatch.setattr(apply_subtitles, "script_of_source",
                        lambda *args, **kwargs: pytest.fail("clamp 不该读源片文案"))


def _clamp(lines: list[dict], old: list[tuple[int, int]],
           new: list[tuple[int, int]], *, digital: bool = False):
    timeline = _timeline(lines, digital=digital)
    subtitles, warning = apply_subtitles.subtitles_for(
        None, timeline,
        [{"start_frame": s, "end_frame": e} for s, e in new],
        MODE_CLAMP, old)
    assert warning == ""
    return subtitles["lines"]


class TestNoGeneration:
    def test_拉长盖住新原片段_不生成新行(self):
        lines = [_line("se_80", 80, 120, "跨接缝A"), _line("se_150", 150, 180, "保留段B")]
        old = _ranges((0, 100), (100, 200))
        new = _ranges((0, 100), (100, 200), (200, 300))   # 拉长，多盖 200–300

        result = _clamp(lines, old, new)

        assert result == lines

    def test_没文案时行为和不读文案一致(self):
        """clamp 不依赖缓存在不在：没有 script_of_source 也照样只夹紧/平移。"""
        lines = [_line("se_30", 30, 60, "原来就有")]
        old = _ranges((0, 100))

        result = _clamp(lines, old, old)

        assert result == lines


class TestClampGeometry:
    def test_缩短_夹紧不删文字(self):
        lines = [_line("se_150", 150, 180, "被截断的句子")]

        result = _clamp(lines, _ranges((100, 200)), _ranges((100, 160)))

        assert [(row["id"], row["start_frame"], row["end_frame"]) for row in result] == [
            ("se_150", 150, 160)]
        assert result[0]["text"] == "被截断的句子"

    def test_整段移动_字幕跟着平移(self):
        lines = [_line("se_80", 80, 120, "跨接缝")]
        old = _ranges((0, 100), (100, 200))
        new = _ranges((300, 400), (400, 500))

        result = _clamp(lines, old, new)

        assert [(row["start_frame"], row["end_frame"]) for row in result] == [(380, 420)]

    def test_跨接缝行不无谓夹短(self):
        lines = [_line("se_80", 80, 120, "跨接缝")]
        old = _ranges((0, 100), (100, 200))

        result = _clamp(lines, old, old)

        assert (result[0]["start_frame"], result[0]["end_frame"]) == (80, 120)


class TestDeleteMiddle:
    def test_只删被删段的行_其他段和区间外行原样(self):
        lines = [_line("se_80", 80, 120, "跨接缝A"),
                 _line("se_150", 150, 180, "保留段B"),
                 _line("se_220", 220, 260, "被删段C"),
                 _line("se_190", 190, 210, "跨界D"),
                 _line("se_320", 320, 360, "保留段E"),
                 _line("se_500", 500, 540, "区间外手建")]
        old = _ranges((0, 100), (100, 200), (200, 300), (300, 400))
        new = _ranges((0, 100), (100, 200), (300, 400))   # 删掉中间 200–300

        result = _clamp(lines, old, new)

        by_id = {row["id"]: row for row in result}
        assert list(by_id) == ["se_80", "se_150", "se_190", "se_320", "se_500"]
        assert (by_id["se_80"]["start_frame"], by_id["se_80"]["end_frame"]) == (80, 120)
        assert (by_id["se_150"]["start_frame"], by_id["se_150"]["end_frame"]) == (150, 180)
        assert (by_id["se_190"]["start_frame"], by_id["se_190"]["end_frame"]) == (190, 200)
        assert (by_id["se_320"]["start_frame"], by_id["se_320"]["end_frame"]) == (320, 360)
        assert (by_id["se_500"]["start_frame"], by_id["se_500"]["end_frame"]) == (500, 540)
        assert "被删段C" not in {row["text"] for row in result}


class TestGuards:
    def test_数字人工程原样返回(self):
        lines = [_line("se_1", 0, 30, "整轨字幕")]
        timeline = _timeline(lines, digital=True)

        subtitles, warning = apply_subtitles.subtitles_for(
            None, timeline, [{"start_frame": 0, "end_frame": 100}], MODE_CLAMP, [])

        assert subtitles["lines"] == lines
        assert warning == ""

    def test_请求模型接受_clamp(self):
        request = SaveBrollIntervalsRequest(version=1, subtitles_mode="clamp")

        assert request.subtitles_mode == MODE_CLAMP
