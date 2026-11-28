"""配镜流水线和检测的接线：DetectionConfig 真传、beats 收到检测块、边界精修接上。"""

from contextlib import nullcontext
from types import SimpleNamespace

from server.api import matching_pipeline
from server.domain.video.brolls import BrollInterval, DetectionConfig
from server.domain.video.detector import DetectionResult
from server.domain.video.script import Caption
from server.domain.video.style import StyleUnit


def detection(blocks) -> DetectionResult:
    return DetectionResult(
        total_frames=600, total_shots=2, talking_shots=0,
        replaceable=[BrollInterval(start, end, 0.95, 1) for start, end in blocks])


def captions() -> list[Caption]:
    return [Caption(index * 100, index * 100 + 100, f"第{index}句") for index in range(6)]


def unit(start: int, frames: int) -> StyleUnit:
    return StyleUnit(scene="对镜展示", strategy="利益点", frames=frames,
                     start_frame=start, text="文案")


class TestDetectionConfig:
    def test_配置段真传给_DetectionConfig(self):
        state = SimpleNamespace(config=SimpleNamespace(
            detection={"max_broll_sec": 3.0, "high": 0.8}))

        settings = matching_pipeline._detection_config(state)

        assert isinstance(settings, DetectionConfig)
        assert settings.max_broll_sec == 3.0
        assert settings.high == 0.8

    def test_没有配置段就返回_None_用默认值(self):
        state = SimpleNamespace(config=SimpleNamespace())

        assert matching_pipeline._detection_config(state) is None

    def test_坏值跳过不炸(self):
        state = SimpleNamespace(config=SimpleNamespace(
            detection={"max_broll_sec": "坏值", "high": 0.7}))

        settings = matching_pipeline._detection_config(state)

        assert settings.max_broll_sec == DetectionConfig().max_broll_sec
        assert settings.high == 0.7


class TestSplitUnits:
    def test_传检测块时按块切_素材片带块首尾(self):
        blocks = [(0, 300), (300, 600)]
        units = [unit(0, 100), unit(100, 300), unit(300, 600)]

        pieces, lines_of = matching_pipeline._split_units(
            units, captions(), 30.0, matching_pipeline.SegmentConfig(mode="sentence"),
            detection(blocks).replaceable)

        assert pieces, "应该有素材片"
        assert all(piece.block_start_frame in (0, 300) for piece in pieces)
        assert {piece.block_start_frame for piece in pieces} == {0, 300}
        assert all(piece.sentence_count >= 0 for piece in pieces)
        assert sum(lines_of.values()) == len(captions())


class TestPlanCrossFilmAvoid:
    def test_跨片避开的哈希真传进_match_film(self, monkeypatch, tmp_path):
        """2026-11-26 的回归：_plan_of 里误用了流水线的 ctx，配镜阶段直接 NameError。"""
        captured = {}

        def fake_match_film(*args, **kwargs):
            captured["avoid"] = kwargs.get("avoid")
            return object()

        def fake_build_plan(film, project, detection, units, profiles, **kwargs):
            return SimpleNamespace(to_dict=lambda: {"segments": []})

        monkeypatch.setattr(matching_pipeline, "mimo_chooser", lambda *a, **k: object())
        monkeypatch.setattr(matching_pipeline, "cached_chooser",
                            lambda chooser, *a, **k: SimpleNamespace(stats={}))
        monkeypatch.setattr(matching_pipeline, "match_film", fake_match_film)
        monkeypatch.setattr(matching_pipeline, "build_plan", fake_build_plan)
        monkeypatch.setattr(matching_pipeline, "attach_segment_meta",
                            lambda *args, **kwargs: {"segments": []})

        class Trace:
            def count(self, *args):
                return None

            def stage(self, name):
                return nullcontext()

        plan = matching_pipeline._plan_of(
            SimpleNamespace(config=SimpleNamespace(vision_api_key="k")),
            SimpleNamespace(id="普拉提", teacher_names=()),
            detection([(0, 300)]),
            [unit(0, 100)],
            SimpleNamespace(captions=[]),
            {},
            "ast_1", 30.0,
            {"pairs": tmp_path / "没有这个文件.json",
             "picks": tmp_path / "picks.json"},
            lambda *args: None,
            ([], {}),
            avoid={"已用素材哈希"},
            trace=Trace(),
        )

        assert captured["avoid"] == {"已用素材哈希"}
        assert plan == {"segments": []}


class TestRefineBoundaries:
    def test_精修结果写回检测结果并带提醒(self, monkeypatch):
        from server.domain.video import boundaries

        def fake_refine(video, intervals, fps, refiner, config=None):
            rows = [BrollInterval(item.start_frame + 1, item.end_frame - 1,
                                  item.confidence, item.shots, item.reasons)
                    for item in intervals]
            return rows, ("边界复核：2 处微调",)

        monkeypatch.setattr(boundaries, "refine_boundaries", fake_refine)
        result = detection([(100, 200)])

        refined = matching_pipeline._refine_detection("v.mp4", 30.0, result, None)

        assert (refined.replaceable[0].start_frame,
                refined.replaceable[0].end_frame) == (101, 199)
        assert "边界复核" in "".join(refined.warnings)

    def test_接口没交付就原样返回不崩(self, monkeypatch):
        from server.domain.video import boundaries

        def boom(*args, **kwargs):
            raise RuntimeError("还没交付")

        monkeypatch.setattr(boundaries, "refine_boundaries", boom)
        result = detection([(100, 200)])

        refined = matching_pipeline._refine_detection("v.mp4", 30.0, result, None)

        assert refined is result
