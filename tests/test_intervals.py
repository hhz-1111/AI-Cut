"""手工空镜区间 → brolls 的规则测试（纯逻辑，不碰接口/素材库）。

盯的是编辑器会真的发出的非法数据：没排序、压在一起、超出片长、太短、没选素材。
这些必须当场 422 说人话，不能等渲染时才炸。
"""

import pytest

from server.domain.video.intervals import (
    IntervalError,
    brolls_from_intervals,
    MIN_INTERVAL_FRAMES,
)


def interval(start: int, end: int, asset: str = "m1", **kwargs) -> dict:
    return {"start_frame": start, "end_frame": end, "asset_id": asset, **kwargs}


def spans(brolls: list[dict]) -> list[tuple[int, int]]:
    return [(row["start_frame"], row["end_frame"]) for row in brolls]


def test_区间按顺序变成_broll():
    brolls = brolls_from_intervals(
        [interval(10, 40), interval(40, 70)], "普拉提", duration_frames=300)

    assert spans(brolls) == [(10, 40), (40, 70)]
    assert [row["id"] for row in brolls] == ["br_manual_1", "br_manual_2"]
    assert brolls[0]["fit"] == {"mode": "cover_crop"}
    assert brolls[0]["asset"] == {"asset_id": "m1", "src_in_frame": 0}
    assert brolls[0]["status"] == "manual"


def test_每条_broll_带语义():
    brolls = brolls_from_intervals(
        [interval(10, 40, "普拉提/利益点/m1", category="利益点",
                  category_short="利益点", origin="ai")],
        "普拉提", duration_frames=300)

    assert brolls[0]["semantics"] == {"project": "普拉提", "category": "利益点",
                                      "category_short": "利益点", "origin": "ai"}


def test_origin_缺省是_manual():
    brolls = brolls_from_intervals([interval(10, 40)], "普拉提", duration_frames=300)

    assert brolls[0]["semantics"]["origin"] == "manual"


def test_空列表表示全部恢复原片():
    assert brolls_from_intervals([], "普拉提", duration_frames=300) == []


class TestSrcIn:
    def test_素材起点原样写进_broll(self):
        brolls = brolls_from_intervals(
            [interval(10, 40, src_in_frame=126)], "普拉提", duration_frames=300)

        assert brolls[0]["asset"] == {"asset_id": "m1", "src_in_frame": 126}

    def test_没给素材起点默认_0(self):
        brolls = brolls_from_intervals(
            [interval(10, 40)], "普拉提", duration_frames=300)

        assert brolls[0]["asset"]["src_in_frame"] == 0


def test_最短帧数就是校验器那条线():
    from server.domain.timeline.validator import ValidationConfig

    assert MIN_INTERVAL_FRAMES == ValidationConfig().min_broll_frames


class TestRejects:
    def test_没按起点排序要报人话(self):
        with pytest.raises(IntervalError) as err:
            brolls_from_intervals([interval(40, 70), interval(10, 40)], "p", 300)

        assert "排序" in str(err.value)

    def test_压在一起要报重叠帧数(self):
        with pytest.raises(IntervalError) as err:
            brolls_from_intervals([interval(10, 70), interval(40, 90)], "p", 300)

        assert "压在一起" in str(err.value)
        assert "30" in str(err.value)

    def test_起止反过来要报错(self):
        with pytest.raises(IntervalError) as err:
            brolls_from_intervals([interval(70, 40)], "p", 300)

        assert "起止不对" in str(err.value)

    def test_超出片长要报错(self):
        with pytest.raises(IntervalError) as err:
            brolls_from_intervals([interval(10, 400)], "p", 300)

        assert "超出" in str(err.value)

    def test_负数起点要报错(self):
        with pytest.raises(IntervalError):
            brolls_from_intervals([interval(-5, 40)], "p", 300)

    def test_太短要报错(self):
        with pytest.raises(IntervalError) as err:
            brolls_from_intervals([interval(10, 10 + MIN_INTERVAL_FRAMES - 1)], "p", 300)

        assert "太短" in str(err.value)

    def test_刚好最短帧可以过(self):
        brolls = brolls_from_intervals(
            [interval(10, 10 + MIN_INTERVAL_FRAMES)], "p", 300)

        assert len(brolls) == 1

    def test_没选素材要报错(self):
        with pytest.raises(IntervalError) as err:
            brolls_from_intervals([interval(10, 40, asset="")], "p", 300)

        assert "没选素材" in str(err.value)

    def test_首尾相接不算重叠(self):
        brolls = brolls_from_intervals(
            [interval(10, 40), interval(40, 70)], "p", 300)

        assert len(brolls) == 2
