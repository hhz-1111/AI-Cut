"""切点以画面镜头为主（3.2）：镜头边界优先、均分兜底、跨 unit 取覆盖最多的画面。

真实病例（doc-A B2/B4）：原片空镜块 618–778 @25fps 里其实切了两个镜头
（618–723 / 723–778），旧代码按句子边界切，把两种画面配成了一条素材。
现在同一条数下先试镜头边界，切不出合法条数（每条 2~4.5 秒）才退回句子边界、最后均分。
"""

from types import SimpleNamespace

from server.domain.video.brolls import BrollInterval, Shot
from server.domain.video.detector import DetectionResult
from server.domain.video.beats import SegmentConfig, split_units_by_lines
from server.domain.video.match import Piece, SegmentMatch
from server.domain.video.matching import FilmMatch
from server.domain.video.materials import MaterialProfile
from server.domain.video.plan import (build_plan, merge_short_segments,
                                      units_from_detection, with_labels)
from server.domain.video.project import Category, Project
from server.domain.video.script import Caption
from server.domain.video.style import StyleUnit

FPS = 30.0


def unit(start: int, frames: int, strategy: str = "利益点",
         scene: str = "对镜展示") -> StyleUnit:
    return StyleUnit(text="", scene=scene, strategy=strategy, frames=frames,
                     start_frame=start)


def caption(start: int, frames: int, text: str = "一句话") -> Caption:
    return Caption(start_frame=start, end_frame=start + frames, text=text)


def block(start: int, end: int):
    return SimpleNamespace(start_frame=start, end_frame=end)


def split(block_start: int, block_end: int, units, captions, fps: float = FPS,
          grouper=None):
    return split_units_by_lines(
        units, captions, fps, SegmentConfig(mode="sentence"),
        intervals=[block(block_start, block_end)], grouper=grouper)


class TestShotBoundaryPriority:
    def test_同一条数下镜头边界优先于句子边界(self):
        # 块 0-240（8 秒）：镜头边界 110 和句子起点 120 都切得出 2 条合法片，
        # 但镜头边界优先 —— 不能让句子边界切在同一个镜头中间。
        units = [unit(0, 110), unit(110, 130)]

        pieces, _ = split(0, 240, units, [caption(120, 120)])

        assert [piece.start_frame for piece in pieces] == [0, 110]
        assert [piece.frames for piece in pieces] == [110, 130]

    def test_镜头边界切不出合法条数就退回句子边界(self):
        # 镜头边界在 10 帧处：切出来 10/230 帧，10 帧那条太短（<2 秒）→ 不合法，
        # 退回句子边界 120。
        units = [unit(0, 10), unit(10, 230)]

        pieces, _ = split(0, 240, units, [caption(120, 120)])

        assert [piece.start_frame for piece in pieces] == [0, 120]

    def test_镜头和句子都不行就按帧均分(self):
        units = [unit(0, 10), unit(10, 230)]

        pieces, _ = split(0, 240, units, [caption(0, 240, "")])

        assert [piece.start_frame for piece in pieces] == [0, 120]

    def test_docA_618到778按镜头切成两段(self):
        # 25fps、160 帧 = 6.4 秒；镜头边界 723 → 105/55 帧（4.2/2.2 秒）都合法。
        # 句子边界 700 也合法（82/78），但镜头优先。
        units = [unit(618, 105, "对着手机练习"), unit(723, 55, "户外运动")]

        pieces, _ = split(618, 778, units, [caption(700, 78)], fps=25.0)

        assert [piece.start_frame for piece in pieces] == [618, 723]
        assert [piece.frames for piece in pieces] == [105, 55]
        assert [piece.strategy for piece in pieces] == ["对着手机练习", "户外运动"]


class TestWidestUnit:
    def test_跨两个镜头取覆盖帧数最多的那个(self):
        # 均分切在 120：第一片覆盖镜头 A 100 帧 / B 20 帧 → 取 A；
        # 第二片覆盖 B 20 帧 / C 100 帧 → 取 C。
        units = [unit(0, 100, "策略A", "场景A"),
                 unit(100, 40, "策略B", "场景B"),
                 unit(140, 100, "策略C", "场景C")]

        pieces, _ = split(0, 240, units, [])

        assert [piece.start_frame for piece in pieces] == [0, 120]
        assert [piece.strategy for piece in pieces] == ["策略A", "策略C"]
        assert [piece.scene for piece in pieces] == ["场景A", "场景C"]

    def test_计划里记跨了哪几个镜头(self):
        detection = DetectionResult(
            total_frames=240, total_shots=3, talking_shots=0,
            replaceable=[BrollInterval(start_frame=0, end_frame=240,
                                       confidence=0.95, shots=3)],
            shots=(Shot(0, 100), Shot(100, 140), Shot(140, 240)),
            kinds=("做动作",) * 3, scenes=("场景A", "场景B", "场景C"))
        labeled = with_labels(units_from_detection(detection),
                              [{"strategy": "策略A"},
                               {"strategy": "策略B"},
                               {"strategy": "策略C"}])
        pieces, _ = split_units_by_lines(labeled, [], FPS,
                                         SegmentConfig(mode="sentence"),
                                         intervals=detection.replaceable)

        assert [piece.start_frame for piece in pieces] == [0, 120]
        matches = tuple(
            SegmentMatch(unit.start_frame, unit.end_frame, unit.text,
                         pieces=(Piece(unit.start_frame, unit.end_frame, "m1"),))
            for unit in pieces)
        film = FilmMatch(film="v01", project="普拉提", matches=matches)
        profiles = {"m1": MaterialProfile(asset_id="m1", filename="m1.mp4",
                                          project="普拉提", group="利益点",
                                          content_hash="m1", frames=240)}
        project = Project(id="普拉提", categories=(Category("利益点", "身材"),))

        plan = build_plan(film, project, detection, pieces, profiles, fps=FPS)
        data = plan.to_dict()

        assert [row["spans_units"] for row in data["segments"]] == [
            [0, 100], [100, 140]]
        # 画面描述跟着覆盖最多的镜头走，不再静默取起点那一镜。
        assert [row["strategy"] for row in data["segments"]] == ["策略A", "策略C"]


def segment(start: int, end: int, strategy: str = "对着手机练习",
            block_span: tuple[int, int] = (0, 120), **extra) -> dict:
    item = {"start_frame": start, "end_frame": end,
            "start_sec": start / FPS, "end_sec": end / FPS,
            "duration_sec": (end - start) / FPS, "script": "文案",
            "scene": "画面", "mode": "测试", "category": strategy,
            "pieces": [], "block_start_frame": block_span[0],
            "block_end_frame": block_span[1]}
    if strategy is not None:
        item["strategy"] = strategy
    item.update(extra)
    return item


def plan_of(*segments) -> dict:
    return {"project": "普拉提", "total_frames": 300, "fps": FPS,
            "segments": list(segments)}


class TestStrategyMerge:
    def test_不同_strategy_不合并(self):
        # 同块 + 首尾相接 + 一段只有 1 秒，但一个是"对着手机练习"、
        # 一个是"室外走路背影"：并成一段就成了一条素材糊两种画面。
        plan = plan_of(segment(0, 30, "对着手机练习"),
                       segment(30, 120, "室外走路背影"))

        merged = merge_short_segments(plan, min_sec=1.2, max_sec=4.5)["segments"]

        assert len(merged) == 2

    def test_相同_strategy_照常合并(self):
        plan = plan_of(segment(0, 30, "户外运动"),
                       segment(30, 120, "户外运动"))

        merged = merge_short_segments(plan, min_sec=1.2, max_sec=4.5)["segments"]

        assert len(merged) == 1
        assert (merged[0]["start_frame"], merged[0]["end_frame"]) == (0, 120)

    def test_老计划没有_strategy_字段保持老行为(self):
        plan = plan_of(segment(0, 30, None), segment(30, 120, None))

        merged = merge_short_segments(plan, min_sec=1.2, max_sec=4.5)["segments"]

        assert len(merged) == 1

    def test_合并后跨的镜头取并集(self):
        plan = plan_of(segment(0, 30, "户外运动", spans_units=[0, 100]),
                       segment(30, 120, "户外运动", spans_units=[100, 140]))

        merged = merge_short_segments(plan, min_sec=1.2, max_sec=4.5)["segments"]

        assert merged[0]["spans_units"] == [0, 100, 140]
