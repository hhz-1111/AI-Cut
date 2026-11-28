"""合并连续段：几段短空镜拼成一条更长的 broll。"""

import pytest

from server.domain.video.apply_plan import (
    PlanApplyError,
    brolls_from_plan,
    merged_spans,
)


def segment(start: int, end: int, asset: str = "m1", category: str = "") -> dict:
    return {"start_frame": start, "end_frame": end,
            "category": category, "category_short": category,
            "pieces": [{"asset_id": asset, "start_frame": start,
                        "end_frame": end, "src_in_frame": 0}]}


def plan_of(*segments) -> dict:
    return {"project": "普拉提", "segments": list(segments)}


class TestMergedBroll:
    def test_相邻两段合并成一条_broll(self):
        plan = plan_of(segment(100, 130, "m1", "痛点"), segment(130, 200, "m2", "动作"))

        brolls = brolls_from_plan(plan, merges=[[0, 1]])

        assert len(brolls) == 1
        assert (brolls[0]["start_frame"], brolls[0]["end_frame"]) == (100, 200)
        assert brolls[0]["id"] == "br_plan_merged_1"
        assert brolls[0]["asset"] == {"asset_id": "m2", "src_in_frame": 0}
        assert brolls[0]["semantics"] == {
            "project": "普拉提", "category": "动作", "category_short": "动作",
            "segment_index": 0, "merged_from": [0, 1],
        }

    def test_三段也能合并(self):
        plan = plan_of(segment(0, 20, "a"), segment(20, 40, "b"), segment(40, 70, "c"))

        brolls = brolls_from_plan(plan, merges=[[0, 1, 2]])

        assert len(brolls) == 1
        assert (brolls[0]["start_frame"], brolls[0]["end_frame"]) == (0, 70)
        assert brolls[0]["semantics"]["merged_from"] == [0, 1, 2]

    def test_不在合并组里的段保持原样(self):
        plan = plan_of(segment(0, 20, "a"), segment(20, 40, "b"), segment(40, 60, "c"))

        brolls = brolls_from_plan(plan, merges=[[1, 2]])

        assert [row["id"] for row in brolls] == ["br_plan_1_1", "br_plan_merged_1"]
        assert [row["start_frame"] for row in brolls] == [0, 20]

    def test_合并组编号按组首排序(self):
        plan = plan_of(*(segment(start, start + 20, asset=f"m{index}")
                         for index, start in enumerate((0, 20, 40, 60))))

        brolls = brolls_from_plan(plan, merges=[[2, 3], [0, 1]])

        assert [row["id"] for row in brolls] == ["br_plan_merged_1", "br_plan_merged_2"]
        assert [row["start_frame"] for row in brolls] == [0, 40]

    def test_最长段有_override_就优先用它(self):
        plan = plan_of(segment(100, 130, "short"), segment(130, 200, "long"))

        brolls = brolls_from_plan(plan, overrides={0: "manual_short", 1: "manual_long"},
                                  merges=[[0, 1]])

        assert brolls[0]["asset"]["asset_id"] == "manual_long"

    def test_最长段没有_override_时用组内最早的那个(self):
        plan = plan_of(segment(100, 130, "short", "痛点"),
                       segment(130, 200, "long", "动作"))

        brolls = brolls_from_plan(plan, overrides={0: "manual_short"}, merges=[[0, 1]])

        assert brolls[0]["asset"]["asset_id"] == "manual_short"
        assert brolls[0]["semantics"] == {
            "project": "普拉提", "category": "痛点", "category_short": "痛点",
            "segment_index": 0, "merged_from": [0, 1],
        }

    def test_组内都没有素材要报人话(self):
        plan = plan_of({"start_frame": 0, "end_frame": 20, "pieces": []},
                       {"start_frame": 20, "end_frame": 40, "pieces": []})

        with pytest.raises(PlanApplyError) as err:
            brolls_from_plan(plan, merges=[[0, 1]])

        assert "没有配素材" in str(err.value)


class TestMergeValidation:
    def test_一组至少要两段(self):
        with pytest.raises(PlanApplyError) as err:
            brolls_from_plan(plan_of(segment(0, 20)), merges=[[0]])

        assert "至少要两段" in str(err.value)

    def test_必须严格连续(self):
        plan = plan_of(segment(0, 20), segment(20, 40), segment(40, 60))

        with pytest.raises(PlanApplyError) as err:
            brolls_from_plan(plan, merges=[[0, 2]])

        assert "连续的段" in str(err.value)

    def test_段号越界(self):
        with pytest.raises(PlanApplyError) as err:
            brolls_from_plan(plan_of(segment(0, 20)), merges=[[0, 1]])

        assert "越界" in str(err.value)

    def test_一段不能进两个合并组(self):
        plan = plan_of(segment(0, 20), segment(20, 40), segment(40, 60))

        with pytest.raises(PlanApplyError) as err:
            brolls_from_plan(plan, merges=[[0, 1], [1, 2]])

        assert "两个合并组" in str(err.value)

    def test_含保留原空镜的段不能合并(self):
        plan = plan_of(segment(0, 20), segment(20, 40))

        with pytest.raises(PlanApplyError) as err:
            brolls_from_plan(plan, skips=[1], merges=[[0, 1]])

        assert "保留原空镜" in str(err.value)

    def test_段间有空隙不能合并(self):
        plan = plan_of(segment(0, 20), segment(30, 50))

        with pytest.raises(PlanApplyError) as err:
            brolls_from_plan(plan, merges=[[0, 1]])

        assert str(err.value) == "第 1 段和第 2 段中间有空隙，不能合并"


class TestMergedSpans:
    def test_合并组里每个段都拿到总区间(self):
        plan = plan_of(segment(100, 130), segment(130, 200))

        assert merged_spans(plan, [[0, 1]]) == {0: (100, 200), 1: (100, 200)}

    def test_没有合并时是空的(self):
        assert merged_spans(plan_of(segment(0, 20)), []) == {}
