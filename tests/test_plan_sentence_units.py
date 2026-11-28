"""分镜计划的两处新逻辑：段级元信息（几句/哪个原片区间）和"按句数合并"。

守的是方案里的两条：计划要能显示"原片 N 段区间 → M 段、每段几句"；
1.2 秒合并规则不能把 2 句一段并回 3~4 句。
"""

from server.domain.video import BrollInterval, DetectionResult
from server.domain.video.beats import SegmentConfig
from server.domain.video.plan import attach_segment_meta, merge_short_segments
from server.domain.video.script import Caption

FPS = 30.0


def detection(intervals, total=1200) -> DetectionResult:
    return DetectionResult(
        total_frames=total, total_shots=10, talking_shots=3,
        replaceable=[BrollInterval(start_frame=start, end_frame=end,
                                   confidence=0.95, shots=1)
                     for start, end in intervals])


def segment(start: int, end: int, lines: int | None = 2, strategy: str = "利益点") -> dict:
    item = {"start_frame": start, "end_frame": end, "start_sec": start / FPS,
            "end_sec": end / FPS, "duration_sec": (end - start) / FPS,
            "strategy": strategy, "category": strategy, "pieces": []}
    if lines is not None:
        item["lines"] = lines
    return item


def plan_of(segments, fps=FPS) -> dict:
    return {"fps": fps, "segments": segments}


def test_元信息补区间清单和句数():
    plan = plan_of([segment(0, 60), segment(60, 120)])
    captions = [Caption(0, 30, "一"), Caption(30, 60, "二"),
                Caption(60, 90, "三"), Caption(90, 120, "四")]
    result = attach_segment_meta(plan, detection([(0, 120)]), captions,
                                 {0: 2, 60: 2}, FPS)
    assert result["source_intervals"] == [
        {"start_frame": 0, "end_frame": 120, "shots": 1, "lines": 4}]
    assert [item["lines"] for item in result["segments"]] == [2, 2]
    assert [item["source_category"] for item in result["segments"]] == ["利益点", "利益点"]
    assert [item["source_interval_index"] for item in result["segments"]] == [0, 0]


def test_元信息_段不在任何区间时索引为负():
    result = attach_segment_meta(plan_of([segment(500, 560)]), detection([(0, 100)]),
                                 [], {}, FPS)
    assert result["segments"][0]["source_interval_index"] == -1


def test_元信息_带子类提示和父类():
    item = segment(0, 60)
    item["category"] = "利益点/腰腹"
    result = attach_segment_meta(plan_of([item]), detection([(0, 120)]), [],
                                 {0: 2}, FPS, hints={0: "利益点/腰腹"})
    got = result["segments"][0]
    assert got["subcategory_hint"] == "利益点/腰腹"
    assert got["category_parent"] == "利益点"


def test_两句一段不会被一秒二规则并掉():
    # 两段各 2 秒（60 帧）都有 2 句：既不短也不是没字幕 → 不合并
    plan = plan_of([segment(0, 60), segment(60, 120)])
    result = merge_short_segments(plan, min_sec=1.2, max_sec=4.5,
                                  config=SegmentConfig(mode="sentence"))
    assert len(result["segments"]) == 2


def test_太短的段仍会并_但受四句上限约束():
    # 第一段 1 秒（30 帧）2 句 + 第二段 3 秒 2 句：短 → 合并后 4 句，正好上限
    plan = plan_of([segment(0, 30), segment(30, 120)])
    result = merge_short_segments(plan, min_sec=1.2, max_sec=4.5,
                                  config=SegmentConfig(mode="sentence"))
    assert len(result["segments"]) == 1
    assert result["segments"][0]["lines"] == 4


def test_合并后超过四句就不并():
    # 短段 2 句 + 3 句 → 5 句，超硬上限 → 不并
    plan = plan_of([segment(0, 30, lines=2), segment(30, 120, lines=3)])
    result = merge_short_segments(plan, min_sec=1.2, max_sec=4.5,
                                  config=SegmentConfig(mode="sentence"))
    assert len(result["segments"]) == 2


def test_老计划没有句数字段时退回按秒旧规则():
    plan = plan_of([segment(0, 30, lines=None), segment(30, 120, lines=None)])
    result = merge_short_segments(plan, min_sec=1.2, max_sec=4.5,
                                  config=SegmentConfig(mode="sentence"))
    assert len(result["segments"]) == 1


def test_不传配置时完全是老行为():
    plan = plan_of([segment(0, 60), segment(60, 100)])
    result = merge_short_segments(plan, min_sec=1.2, max_sec=4.5, config=None)
    assert len(result["segments"]) == 2  # 60+40 帧 = 3.3 秒，没有短段


def test_合并后的区间和时长正确():
    plan = plan_of([segment(0, 30), segment(30, 120)])
    merged = merge_short_segments(plan, min_sec=1.2, max_sec=4.5,
                                  config=SegmentConfig(mode="sentence"))["segments"][0]
    assert (merged["start_frame"], merged["end_frame"]) == (0, 120)
    assert merged["duration_sec"] == 4.0
