"""写回：一段素材片写一条 broll（带计划入点）；同一块内多条首尾相接、不许有空档。"""

import pytest

from server.domain.video.apply_plan import (
    PlanApplyError,
    blocks_from_plan,
    brolls_from_plan,
)


def piece(asset: str, start: int, end: int, src: int = 0) -> dict:
    return {"asset_id": asset, "start_frame": start, "end_frame": end,
            "src_in_frame": src}


def segment(start: int, end: int, pieces: list[dict],
            block: tuple[int, int] | None = None) -> dict:
    item = {"start_frame": start, "end_frame": end, "pieces": pieces}
    if block:
        item["block_start_frame"], item["block_end_frame"] = block
    return item


def test_每条素材片写一条_broll_入点用计划里的值():
    plan = {"project": "普拉提", "segments": [
        segment(1000, 1060, [piece("m1", 1000, 1060, src=180)]),
        segment(1060, 1120, [piece("m2", 1060, 1120, src=240)]),
    ]}

    brolls = brolls_from_plan(plan)

    assert [(row["start_frame"], row["end_frame"]) for row in brolls] == [
        (1000, 1060), (1060, 1120)]
    assert brolls[0]["asset"] == {"asset_id": "m1", "src_in_frame": 180}
    assert brolls[1]["asset"] == {"asset_id": "m2", "src_in_frame": 240}


def test_同一块多条_broll_首尾相接():
    plan = {"project": "普拉提", "segments": [
        segment(100, 200, [piece("m1", 100, 150, src=30),
                           piece("m2", 150, 200, src=60)], block=(100, 200)),
    ]}

    brolls = brolls_from_plan(plan)

    assert [(row["start_frame"], row["end_frame"]) for row in brolls] == [
        (100, 150), (150, 200)]
    assert all(left["end_frame"] == right["start_frame"]
               for left, right in zip(brolls, brolls[1:]))


def test_素材片中间有空档要报人话():
    plan = {"segments": [segment(100, 200, [piece("m1", 100, 140),
                                            piece("m2", 150, 200)])]}

    with pytest.raises(PlanApplyError) as err:
        brolls_from_plan(plan)

    assert "首尾相接" in str(err.value)


def test_素材片没盖到区间末尾要报人话():
    plan = {"segments": [segment(100, 200, [piece("m1", 100, 150),
                                            piece("m2", 150, 190)])]}

    with pytest.raises(PlanApplyError) as err:
        brolls_from_plan(plan)

    assert "没盖满" in str(err.value)


def test_手动合并组用被选中素材片的入点():
    plan = {"project": "普拉提", "segments": [
        segment(100, 150, [piece("m1", 100, 150, src=90)]),
        segment(150, 200, [piece("m2", 150, 200, src=120)]),
    ]}

    brolls = brolls_from_plan(plan, merges=[[0, 1]])

    assert len(brolls) == 1
    assert (brolls[0]["start_frame"], brolls[0]["end_frame"]) == (100, 200)
    assert brolls[0]["asset"]["src_in_frame"] in {90, 120}


def test_检测块按源帧换算成工程帧():
    plan = {"fps": 30.0, "source_intervals": [
        {"start_frame": 0, "end_frame": 900},
        {"start_frame": 900, "end_frame": 1200},
    ]}

    blocks = blocks_from_plan(plan, 30, 25, [])

    assert blocks == [{"start_frame": 0, "end_frame": 750},
                      {"start_frame": 750, "end_frame": 1000}]


def test_老计划没有检测块就用连续_broll_合出来():
    brolls = [{"start_frame": 10, "end_frame": 20},
              {"start_frame": 20, "end_frame": 30},
              {"start_frame": 40, "end_frame": 50}]

    assert blocks_from_plan({"segments": []}, 30, 30, brolls) == [
        {"start_frame": 10, "end_frame": 30},
        {"start_frame": 40, "end_frame": 50}]
