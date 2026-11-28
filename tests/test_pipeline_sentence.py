"""句级切分的端到端数据链（不花钱、不调模型）：

检测区间 → units_from_detection → 打标 → 按句切 → 计划 → 段元信息。
守住方案的核心：只切原有区间、每段 2 句左右、段仍带原片大类。
"""

from server.domain.video import BrollInterval, DetectionResult, Shot
from server.domain.video.beats import SegmentConfig, check_source_invariants, split_units_by_lines
from server.domain.video.match import Piece, SegmentMatch
from server.domain.video.matching import FilmMatch
from server.domain.video.materials import MaterialProfile
from server.domain.video.plan import (attach_segment_meta, build_plan,
                                      units_from_detection, with_labels)
from server.domain.video.project import Category, Project
from server.domain.video.script import Caption
from server.domain.video.style import StyleUnit

FPS = 30.0


def project() -> Project:
    return Project(id="普拉提", teacher="示例老师甲", teachers=("示例老师甲",),
                   teacher_categories=("示例老师甲老师单人体式",),
                   categories=(Category("利益点", "身材", children=(
                       Category("腰腹"), Category("手臂"))),))


def detection() -> DetectionResult:
    return DetectionResult(
        total_frames=600, total_shots=1, talking_shots=0,
        replaceable=[BrollInterval(start_frame=0, end_frame=600,
                                   confidence=0.95, shots=1)],
        shots=(Shot(0, 600),), kinds=("做动作",),
        scenes=("对镜展示身材",))


def captions() -> list[Caption]:
    return [Caption(index * 120, index * 120 + 120, f"第{index + 1}句")
            for index in range(5)]


def test_一个长区间按句切成三段且仍属于原区间():
    shots = units_from_detection(detection())
    labeled = with_labels(shots, [{"strategy": "利益点", "intents": ["效果展示"]}])
    units, lines_of = split_units_by_lines(labeled, captions(), FPS,
                                           SegmentConfig(mode="sentence"))
    assert [lines_of[unit.start_frame] for unit in units] == [2, 2, 1]
    assert [unit.strategy for unit in units] == ["利益点"] * 3
    assert check_source_invariants([(0, 600)], units) == []


def test_计划里每段带句数和原片区间():
    units, lines_of = split_units_by_lines(
        with_labels(units_from_detection(detection()),
                    [{"strategy": "利益点", "intents": []}]),
        captions(), FPS, SegmentConfig(mode="sentence"))
    matches = tuple(
        SegmentMatch(unit.start_frame, unit.end_frame, unit.text,
                     pieces=(Piece(unit.start_frame, unit.end_frame, "m1"),))
        for unit in units)
    film = FilmMatch(film="v1", project="普拉提", matches=matches)
    profiles = {"m1": MaterialProfile(asset_id="m1", filename="m1.mp4",
                                      project="普拉提", group="利益点/腰腹",
                                      content_hash="m1", frames=120)}
    plan = build_plan(film, project(), detection(), units, profiles,
                      fps=FPS).to_dict()
    plan = attach_segment_meta(plan, detection(), captions(), lines_of, FPS,
                               hints={0: "利益点/腰腹"})

    assert [item["lines"] for item in plan["segments"]] == [2, 2, 1]
    assert plan["source_intervals"][0]["lines"] == 5
    assert plan["segments"][0]["source_category"] == "利益点"
    assert plan["segments"][0]["subcategory_hint"] == "利益点/腰腹"
    assert plan["segments"][0]["source_interval_index"] == 0

