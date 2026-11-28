"""计划里的空镜块字段：素材片带 block_start/end、句数；不同块之间不许合并。"""

from dataclasses import dataclass

from server.domain.video.brolls import BrollInterval
from server.domain.video.detector import DetectionResult
from server.domain.video.match import Piece, SegmentMatch
from server.domain.video.matching import FilmMatch
from server.domain.video.materials import MaterialProfile
from server.domain.video.plan import (attach_segment_meta, build_plan,
                                      merge_short_segments)
from server.domain.video.project import Category, Project
from server.domain.video.script import Caption

FPS = 25.0
PROJECT = Project(id="普拉提", categories=(Category("利益点", "身材变化"),))


@dataclass(frozen=True)
class FakeUnit:
    """subtitle-dev 交付后的 StyleUnit：比现在多 block 字段和 sentence_count。"""

    start_frame: int
    frames: int
    scene: str = "对镜展示"
    strategy: str = "利益点"
    text: str = ""
    block_start_frame: int = 0
    block_end_frame: int = 0
    sentence_count: int = 0


def detection(intervals) -> DetectionResult:
    return DetectionResult(
        total_frames=1200, total_shots=8, talking_shots=2,
        replaceable=[BrollInterval(start_frame=start, end_frame=end,
                                   confidence=0.95, shots=2)
                     for start, end in intervals],
        shots=(), kinds=(), scenes=())


def profile(asset_id: str) -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project="普拉提", group="利益点", frames=900)


def match(start: int, end: int, asset: str) -> SegmentMatch:
    return SegmentMatch(start_frame=start, end_frame=end, script_text="文案",
                        pieces=(Piece(start, end, asset, src_in_frame=120),))


class TestBlockFields:
    def test_素材片带出所属空镜块和句数(self):
        units = [FakeUnit(100, 50, block_start_frame=100, block_end_frame=200,
                          sentence_count=2),
                 FakeUnit(150, 50, block_start_frame=100, block_end_frame=200,
                          sentence_count=2)]
        film = FilmMatch(film="v01", project="普拉提",
                         matches=(match(100, 150, "m1"), match(150, 200, "m2")))
        profiles = {"m1": profile("m1"), "m2": profile("m2")}

        plan = build_plan(film, PROJECT, detection([(100, 200)]), units, profiles,
                          fps=FPS)
        rows = plan.to_dict()

        assert [(row["block_start_frame"], row["block_end_frame"])
                for row in rows["segments"]] == [(100, 200), (100, 200)]
        assert [row["sentences"] for row in rows["segments"]] == [2, 2]
        assert [row["lines"] for row in rows["segments"]] == [2, 2]

    def test_老单元没有块字段就留0_不瞎猜(self):
        class OldUnit:
            start_frame = 100
            frames = 100
            scene = ""
            strategy = ""

        film = FilmMatch(film="v01", project="普拉提",
                         matches=(match(100, 200, "m1"),))
        plan = build_plan(film, PROJECT, detection([(100, 200)]), [OldUnit()],
                          {"m1": profile("m1")}, fps=FPS)

        assert plan.segments[0].block_start_frame == 0
        assert plan.segments[0].sentences == 0

    def test_元信息按检测区间补块字段(self):
        plan = {"fps": FPS, "segments": [
            {"start_frame": 100, "end_frame": 160, "pieces": []},
            {"start_frame": 160, "end_frame": 200, "pieces": []}]}

        result = attach_segment_meta(plan, detection([(100, 200)]),
                                     [Caption(100, 160, "一"), Caption(160, 200, "二")],
                                     {100: 1, 160: 1}, FPS)

        assert [(row["block_start_frame"], row["block_end_frame"])
                for row in result["segments"]] == [(100, 200), (100, 200)]
        assert [row["sentences"] for row in result["segments"]] == [1, 1]


class TestMerge:
    def _segment(self, start: int, end: int, lines: int,
                 block: tuple[int, int]) -> dict:
        return {"start_frame": start, "end_frame": end, "lines": lines,
                "block_start_frame": block[0], "block_end_frame": block[1],
                "pieces": []}

    def test_不同空镜块之间绝不合并(self):
        plan = {"fps": FPS, "segments": [
            self._segment(100, 104, 1, (100, 180)),
            self._segment(104, 180, 1, (100, 180)),
            self._segment(200, 204, 1, (200, 300)),
        ]}
        # 第一对同块、第二对跨块：只允许同块那对合并
        merged = merge_short_segments(plan, min_sec=1.2, max_sec=4.5)

        assert [(row["start_frame"], row["end_frame"])
                for row in merged["segments"]] == [(100, 180), (200, 204)]
