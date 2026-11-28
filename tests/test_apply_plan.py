"""采纳分镜：计划 → brolls；替换段 → 新字幕（别处不补）；keep 模式只筛现有字幕。"""

import pytest

from server.domain.video.apply_plan import (
    PlanApplyError,
    brolls_from_plan,
    ranges_of,
)
from server.domain.video.matching import note_warnings
from server.domain.video.plan import PlanSegment
from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import (
    MODE_KEEP,
    MODE_REGENERATE_CHANGED,
    changed_ranges,
    keep_lines_in_ranges,
    lines_not_in,
    merge_lines,
    ranges_without_lines,
    subtitle_lines,
    subtitle_work,
)


def segment(start: int, end: int, asset: str = "m1", src: int = 0) -> dict:
    return {
        "start_frame": start, "end_frame": end,
        "pieces": [{"asset_id": asset, "start_frame": start,
                    "end_frame": end, "src_in_frame": src}],
    }


def test_自动段按_pieces_写_brolls():
    plan = {"segments": [segment(100, 130, "m1", 7), segment(130, 200, "m2")]}

    brolls = brolls_from_plan(plan)

    assert [(row["start_frame"], row["end_frame"]) for row in brolls] == [(100, 130), (130, 200)]
    assert brolls[0]["asset"] == {"asset_id": "m1", "src_in_frame": 7}
    assert brolls[1]["id"] == "br_plan_2_1"


def test_手动段整段用选的素材():
    plan = {"segments": [segment(100, 130, "auto")]}

    brolls = brolls_from_plan(plan, {0: "manual"})

    assert len(brolls) == 1
    assert brolls[0]["asset"] == {"asset_id": "manual", "src_in_frame": 0}
    assert brolls[0]["start_frame"] == 100 and brolls[0]["end_frame"] == 130


def test_段号越界要报人话():
    with pytest.raises(PlanApplyError) as err:
        brolls_from_plan({"segments": []}, {0: "x"})

    assert "越界" in str(err.value)


def test_没有素材的段跳过_其它段照常写():
    plan = {"segments": [{"start_frame": 0, "end_frame": 30, "pieces": []},
                         segment(30, 60, "m2")]}
    warnings: list[str] = []

    brolls = brolls_from_plan(plan, warnings=warnings)

    assert [(row["start_frame"], row["end_frame"]) for row in brolls] == [(30, 60)]
    assert warnings and "第 1 段" in warnings[0] and "保留原片" in warnings[0]


def test_空段有_note_时_warning_写原因():
    plan = {"segments": [{"start_frame": 0, "end_frame": 30, "pieces": [],
                          "note": "这个项目的素材库里没有能用的空镜素材"}]}
    warnings: list[str] = []

    brolls = brolls_from_plan(plan, warnings=warnings)

    assert brolls == []
    assert "原因：这个项目的素材库里没有能用的空镜素材" in warnings[0]


def test_空段没有_note_时_warning_用默认原因():
    warnings: list[str] = []

    brolls = brolls_from_plan(
        {"segments": [{"start_frame": 0, "end_frame": 30, "pieces": []}]},
        warnings=warnings)

    assert brolls == []
    assert "原因：计划里这一段没有配素材" in warnings[0]


def test_空段手动选了素材照常整段写():
    plan = {"segments": [{"start_frame": 0, "end_frame": 30, "pieces": []}]}

    brolls = brolls_from_plan(plan, {0: "manual"})

    assert brolls[0]["asset"] == {"asset_id": "manual", "src_in_frame": 0}
    assert (brolls[0]["start_frame"], brolls[0]["end_frame"]) == (0, 30)


def test_所有段都没素材时返回空列表和逐段提示():
    plan = {"segments": [{"start_frame": 0, "end_frame": 30, "pieces": [],
                          "note": "这段没读到文案"},
                         {"start_frame": 30, "end_frame": 60, "pieces": [],
                          "note": "这段没读到文案"}]}
    warnings: list[str] = []

    assert brolls_from_plan(plan, warnings=warnings) == []
    assert [text.split("，")[0] for text in warnings] == ["第 1 段没配到素材", "第 2 段没配到素材"]


def test_非空段素材片不连续仍然报错():
    plan = {"segments": [{
        "start_frame": 0, "end_frame": 60,
        "pieces": [{"asset_id": "m1", "start_frame": 0, "end_frame": 20},
                   {"asset_id": "m2", "start_frame": 30, "end_frame": 60}]}]}

    with pytest.raises(PlanApplyError) as err:
        brolls_from_plan(plan)

    assert "首尾相接" in str(err.value)


def test_brolls_区间拿去补字幕():
    brolls = [{"start_frame": 10, "end_frame": 20}, {"start_frame": 30, "end_frame": 40}]

    assert ranges_of(brolls) == [(10, 20), (30, 40)]


class TestPlanNote:
    """P3：计划段保留"为什么没配到素材"，并且汇总进 plan warnings。"""

    def test_段_note_落盘_老计划缺省空串(self):
        assert PlanSegment(start_frame=0, end_frame=30,
                           note="这段没读到文案").to_dict(30)["note"] == "这段没读到文案"
        assert PlanSegment(start_frame=0, end_frame=30).to_dict(30)["note"] == ""

    def test_warnings_按原因去重带段号(self):
        class Match:
            def __init__(self, note):
                self.note = note

        matches = (Match("没读到文案"), Match(""), Match("没读到文案"),
                   Match("素材库里没有能用的空镜"))

        assert note_warnings(matches) == (
            "第 1、3 段没配到素材：没读到文案",
            "第 4 段没配到素材：素材库里没有能用的空镜")

    def test_build_plan_把原因写进段和_warnings(self):
        from server.domain.video.detector import DetectionResult
        from server.domain.video.match import SegmentMatch
        from server.domain.video.matching import FilmMatch
        from server.domain.video.plan import build_plan
        from server.domain.video.project import ProjectCatalog

        project = ProjectCatalog.from_dict(
            {"projects": [{"id": "瑜伽", "categories": {}}]}).by_id("瑜伽")
        film = FilmMatch(film="v", project="瑜伽", matches=(
            SegmentMatch(0, 30, "", note="这段没读到文案"),
            SegmentMatch(30, 60, "", note="这段没读到文案"),
        ))

        plan = build_plan(film, project,
                          DetectionResult(total_frames=60, total_shots=1,
                                          talking_shots=0),
                          [], {}, fps=30.0)
        data = plan.to_dict()

        assert [row["note"] for row in data["segments"]] == ["这段没读到文案"] * 2
        assert data["warnings"] == ["第 1、2 段没配到素材：这段没读到文案"]


def test_每条_broll_带语义_段号从0开始():
    plan = {"project": "普拉提",
            "segments": [segment(100, 130, "m1"), segment(130, 200, "m2")]}

    brolls = brolls_from_plan(plan)

    assert brolls[0]["semantics"] == {"project": "普拉提", "category": "",
                                      "category_short": "", "segment_index": 0}
    assert brolls[1]["semantics"]["segment_index"] == 1


def test_一段拆多片_每条共享同一个段号():
    plan = {"project": "普拉提", "segments": [{
        "start_frame": 100, "end_frame": 200,
        "category": "痛点", "category_short": "痛点",
        "pieces": [{"asset_id": "m1", "start_frame": 100, "end_frame": 150},
                   {"asset_id": "m2", "start_frame": 150, "end_frame": 200}]}]}

    brolls = brolls_from_plan(plan)

    assert [row["semantics"]["segment_index"] for row in brolls] == [0, 0]
    assert {row["semantics"]["category"] for row in brolls} == {"痛点"}
    assert {row["semantics"]["category_short"] for row in brolls} == {"痛点"}


def test_手动覆盖段也带语义():
    plan = {"project": "普拉提", "segments": [{
        "start_frame": 100, "end_frame": 130, "category": "痛点",
        "category_short": "痛点",
        "pieces": [{"asset_id": "auto", "start_frame": 100, "end_frame": 130}]}]}

    brolls = brolls_from_plan(plan, {0: "manual"})

    assert brolls[0]["semantics"] == {"project": "普拉提", "category": "痛点",
                                      "category_short": "痛点", "segment_index": 0}


class TestSkips:
    """保留原空镜：被点 X 的段整段不换，也不补字幕。"""

    def test_跳过第0段就不生成那段broll(self):
        plan = {"segments": [segment(100, 130, "m1"), segment(130, 200, "m2")]}

        brolls = brolls_from_plan(plan, skips=[0])

        assert [(row["start_frame"], row["end_frame"]) for row in brolls] == [(130, 200)]

    def test_跳过的段不查素材(self):
        """保留原画面的段就算没配素材也不该报错 —— 它本来就不换。"""
        plan = {"segments": [{"start_frame": 0, "end_frame": 30, "pieces": []},
                             segment(30, 60, "m2")]}

        brolls = brolls_from_plan(plan, skips=[0])

        assert len(brolls) == 1

    def test_跳过和手动换同一段时以跳过为准(self):
        plan = {"segments": [segment(100, 130, "auto")]}

        brolls = brolls_from_plan(plan, overrides={0: "manual"}, skips=[0])

        assert brolls == []

    def test_跳过段号越界要报人话(self):
        with pytest.raises(PlanApplyError) as err:
            brolls_from_plan({"segments": []}, skips=[0])

        assert "越界" in str(err.value)

    def test_补字幕只用剩下的区间(self):
        plan = {"segments": [segment(100, 130, "m1"), segment(130, 200, "m2")]}

        assert ranges_of(brolls_from_plan(plan, skips=[0])) == [(130, 200)]


def script_of(*rows) -> VideoScript:
    return VideoScript(asset_id="v", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text) for start, end, text in rows))


class TestSubtitleLines:
    def test_只给替换段补字幕(self):
        script = script_of((0, 50, "前面"), (50, 100, "替换段"), (150, 200, "原片其它地方"))

        lines = subtitle_lines(script, [(20, 120)])

        texts = [line["text"] for line in lines]
        assert texts == ["前面", "替换段"]
        assert lines[0]["start_frame"] == 20
        assert lines[-1]["end_frame"] == 120
        assert "原片其它地方" not in texts

    def test_同时跨过块首块尾的半句不烧(self):
        """块只有 30 帧、这句话上下都跨出去：两边都是半句，烧哪边都重复。"""
        script = script_of((0, 100, "一句话"))

        lines = subtitle_lines(script, [(30, 60)])

        assert lines == []

    def test_小空档接上_大空档不动(self):
        script = script_of((0, 40, "A"), (45, 80, "B"), (120, 160, "C"))

        lines = subtitle_lines(script, [(0, 180)])

        assert lines[0]["end_frame"] == 45, "5 帧小洞应该接上"
        assert lines[1]["end_frame"] == 80, "40 帧大洞不该乱补"

    def test_编号按时间排好(self):
        script = script_of((100, 120, "后"), (0, 20, "前"))

        lines = subtitle_lines(script, [(0, 120)])

        assert [line["id"] for line in lines] == ["se_1", "se_2"]
        assert [line["text"] for line in lines] == ["前", "后"]

    def test_块尾被切的句子也要有字幕(self):
        """e268 实测：块 152-227 里三句话，块尾的“笑容自信美好”不能丢。"""
        script = script_of((107, 156, "看着像30岁一样"), (156, 189, "身材凹凸有致"),
                           (189, 232, "笑容自信美好"))

        lines = subtitle_lines(script, [(152, 227)])

        assert [line["text"] for line in lines] == [
            "看着像30岁一样", "身材凹凸有致", "笑容自信美好"]
        assert lines[-1]["end_frame"] == 227

    def test_空区间不生成(self):
        assert subtitle_lines(script_of((0, 10, "x")), [(10, 10)]) == []


def line(start: int, end: int, text: str) -> dict:
    return {"id": f"se_{start}", "start_frame": start, "end_frame": end, "text": text}


class TestKeepLines:
    """keep 模式：只删不再被空镜盖住的字幕行，其它行一个字都不动。"""

    def test_只留与替换区间重叠的行(self):
        lines = [line(0, 20, "前"), line(20, 40, "中"), line(40, 60, "后")]

        kept = keep_lines_in_ranges(lines, [(20, 40)])

        assert [row["text"] for row in kept] == ["中"]

    def test_首尾相接不算重叠(self):
        assert keep_lines_in_ranges([line(0, 20, "贴着")], [(20, 40)]) == []

    def test_保留的行连用户改过的内容一起留着(self):
        edited = {"id": "se_1", "start_frame": 10, "end_frame": 20,
                  "text": "手动改过", "char_times": [{"frame": 10}], "locked": True}

        assert keep_lines_in_ranges([edited], [(0, 30)]) == [edited]


class TestMissingRanges:
    """keep 补生成：只有一条现有字幕都没有的 broll 区间才需要补。"""

    def test_完全没有字幕的区间才算缺失(self):
        lines = [line(20, 40, "中")]

        missing = ranges_without_lines(lines, [(0, 20), (20, 40), (40, 60)])

        assert missing == [(0, 20), (40, 60)]

    def test_有部分重叠就不算缺失(self):
        assert ranges_without_lines([line(10, 15, "一小段")], [(10, 30)]) == []

    def test_合并后按时间排序并保留旧_id(self):
        kept = [{"id": "se_7", "start_frame": 20, "end_frame": 30, "text": "后"},
                {"id": "se_2", "start_frame": 10, "end_frame": 20, "text": "前"}]
        generated = [{"id": "se_1", "start_frame": 0, "end_frame": 10, "text": "补"}]

        merged = merge_lines(kept, generated)

        assert [row["text"] for row in merged] == ["补", "前", "后"]
        # 保留行沿用旧 id（审计 BUG-5），只有新生成行发新号
        assert [row["id"] for row in merged] == ["se_3", "se_2", "se_7"]
        assert kept[0]["id"] == "se_7", "不能改调用方传进来的行"


class TestSubtitleWork:
    """两个采纳接口共用的字幕任务单：哪些行保留、哪些区间重建。"""

    def test_keep_保留现有行_缺失区间才补(self):
        lines = [line(20, 40, "中")]

        work = subtitle_work(MODE_KEEP, lines, [(0, 20), (20, 40), (40, 60)])

        assert [row["text"] for row in work.keep] == ["中"]
        assert work.regenerate == [(0, 20), (40, 60)]

    def test_keep_一条字幕都没有就是全部重建(self):
        work = subtitle_work(MODE_KEEP, [], [(0, 20), (20, 40)])

        assert work.keep == []
        assert work.regenerate == [(0, 20), (20, 40)]

    def test_regenerate_changed_没变的段原样保留(self):
        lines = [line(0, 20, "手动A"), line(20, 40, "手动B")]

        work = subtitle_work(MODE_REGENERATE_CHANGED, lines,
                             [(0, 20), (20, 60)], old_ranges=[(0, 20), (20, 40)])

        assert [row["text"] for row in work.keep] == ["手动A"]
        assert work.regenerate == [(20, 60)]

    def test_regenerate_changed_边界改了整段重建(self):
        lines = [line(0, 20, "手动A")]

        work = subtitle_work(MODE_REGENERATE_CHANGED, lines,
                             [(0, 30)], old_ranges=[(0, 20)])

        assert work.keep == []
        assert work.regenerate == [(0, 30)]

    def test_regenerate_changed_没变的区间缺行也要补(self):
        """跨边界的用户行被删掉时，没变的那段不能留缺口。"""
        lines = [line(15, 45, "跨了两段")]

        work = subtitle_work(MODE_REGENERATE_CHANGED, lines,
                             [(0, 20), (20, 60)], old_ranges=[(0, 20), (20, 40)])

        assert work.keep == []
        assert work.regenerate == [(20, 60), (0, 20)]

    def test_空区间时字幕清空(self):
        work = subtitle_work(MODE_KEEP, [line(0, 20, "前")], [])

        assert work.keep == []
        assert work.regenerate == []

    def test_changed_ranges_只挑不一样的(self):
        assert changed_ranges([(0, 20)], [(0, 20), (20, 40)]) == [(20, 40)]

    def test_lines_not_in_去掉落在区间里的行(self):
        lines = [line(0, 20, "前"), line(20, 40, "后")]

        assert [row["text"] for row in lines_not_in(lines, [(0, 20)])] == ["后"]
