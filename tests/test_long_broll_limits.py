"""3.5 · 4.5 秒收口：合并组不造超长 broll、出片前校验报警、旧计划快照被拒、常量只有一处。

用户拍板（D4）：自动切段守 ≤4.5 秒；手动拖/合并不拦不警告，但自动路径漏出超长段就是 bug。
"""

from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from server.api import apply_support
from server.domain.limits import BROLL_FINE_MAX_SEC, BROLL_MAX_SEC
from server.domain.timeline.models import Broll, Timeline
from server.domain.timeline.validator import ValidationConfig, TimelineValidator
from server.domain.video.apply_plan import brolls_from_plan
from server.domain.video.beats import SEGMENT_VERSION
from server.domain.video.match import MATCH_RULE_VERSION
from server.domain.video.plan import merge_short_segments
from server.domain.video.plan_snapshot import is_fresh

FPS = 30.0


def segment(start: int, end: int, asset: str = "m1") -> dict:
    return {"start_frame": start, "end_frame": end,
            "pieces": [{"asset_id": asset, "start_frame": start,
                        "end_frame": end, "src_in_frame": 0}]}


def plan_of(*segments, fps: float = FPS) -> dict:
    return {"project": "普拉提", "fps": fps, "segments": list(segments)}


class TestMergedGroupLimit:
    def test_合并组不超上限时仍是一条(self):
        plan = plan_of(segment(100, 130), segment(130, 200))

        brolls = brolls_from_plan(plan, merges=[[0, 1]])

        assert len(brolls) == 1
        assert brolls[0]["id"] == "br_plan_merged_1"
        assert (brolls[0]["start_frame"], brolls[0]["end_frame"]) == (100, 200)

    def test_合并组超长就拆回两条(self):
        # 三段各 2 秒，合并后 6 秒 > 4.5 秒：按组内段边界拆成两条，不能造 6 秒 broll。
        plan = plan_of(segment(0, 60), segment(60, 120), segment(120, 180))

        brolls = brolls_from_plan(plan, merges=[[0, 1, 2]])

        assert len(brolls) == 2
        assert [row["id"] for row in brolls] == ["br_plan_merged_1_1", "br_plan_merged_1_2"]
        assert [(row["start_frame"], row["end_frame"]) for row in brolls] == [
            (0, 60), (60, 180)]
        assert all(row["end_frame"] - row["start_frame"] <= int(BROLL_MAX_SEC * FPS)
                   for row in brolls)
        # 两段仍是同一组合并出来的：素材/分类/merged_from 不丢。
        assert all(row["semantics"]["merged_from"] == [0, 1, 2] for row in brolls)
        assert {row["asset"]["asset_id"] for row in brolls} == {"m1"}

    def test_合并组没段边界可切就按均分硬切(self):
        # 一段自己就 6 秒（脏计划）：组里没有内部边界，也必须按上限硬切成多条。
        plan = plan_of(segment(0, 180), segment(180, 210))

        brolls = brolls_from_plan(plan, merges=[[0, 1]])

        assert len(brolls) == 2
        assert [(row["start_frame"], row["end_frame"]) for row in brolls] == [
            (0, 105), (105, 210)]
        assert all(row["end_frame"] - row["start_frame"] <= int(BROLL_MAX_SEC * FPS)
                   for row in brolls)

    def test_配置上限更小时按配置切(self):
        plan = plan_of(segment(0, 60), segment(60, 120))

        brolls = brolls_from_plan(plan, merges=[[0, 1]], max_broll_sec=1.5)

        # 2 秒 ÷ 1.5 秒上限 → 3 条（每条 ≤45 帧）
        assert len(brolls) == 3
        assert all(row["end_frame"] - row["start_frame"] <= 45 for row in brolls)


def make_timeline(brolls) -> Timeline:
    return Timeline(project_id="prj_test", fps=Fraction(30, 1),
                    duration_frames=5400, brolls=brolls, subtitles={"lines": []})


def make_broll(start: int, end: int) -> Broll:
    return Broll(id="br_x", start_frame=start, end_frame=end,
                 asset={"asset_id": "ast_a"})


class TestValidatorTooLong:
    def test_超长空镜只提醒不拦截(self):
        timeline = make_timeline([make_broll(0, 150)])   # 150 帧 @30fps = 5 秒

        result = TimelineValidator().validate(timeline)

        assert result.passed is True
        assert "BROLL_TOO_LONG" in [issue.code for issue in result.issues]
        message = [issue for issue in result.issues
                   if issue.code == "BROLL_TOO_LONG"][0].message
        assert "第 1 个空镜" in message and "5.0 秒" in message

    def test_刚好上限不提醒(self):
        timeline = make_timeline([make_broll(0, 135)])   # 135 帧 = 4.5 秒

        codes = [issue.code for issue in TimelineValidator().validate(timeline).issues]

        assert "BROLL_TOO_LONG" not in codes


class TestPlanSnapshotFreshness:
    def _plan(self, *, segment_version=SEGMENT_VERSION,
              match_rule_version=MATCH_RULE_VERSION,
              segments=None, fps=FPS) -> dict:
        rows = [segment(start, end) for start, end in (segments or [(0, 90)])]
        plan = plan_of(*rows, fps=fps)
        plan["segment_version"] = segment_version
        plan["match_rule_version"] = match_rule_version
        return plan

    def test_当前规则快照可用(self):
        assert is_fresh(self._plan(), segment_version=SEGMENT_VERSION,
                        match_rule_version=MATCH_RULE_VERSION) is True

    def test_没有版本记号的旧快照被拒(self):
        plan = plan_of((0, 90))

        assert is_fresh(plan, segment_version=SEGMENT_VERSION,
                        match_rule_version=MATCH_RULE_VERSION) is False

    def test_规则版本变了就作废(self):
        plan = self._plan(segment_version="0")

        assert is_fresh(plan, segment_version=SEGMENT_VERSION,
                        match_rule_version=MATCH_RULE_VERSION) is False

    def test_超长段的旧快照被拒(self):
        plan = self._plan(segments=[(0, 180)])   # 6 秒

        assert is_fresh(plan, segment_version=SEGMENT_VERSION,
                        match_rule_version=MATCH_RULE_VERSION) is False

    def test_旧快照不会被当成最近方案(self, monkeypatch):
        stale = plan_of((0, 90))   # 没有版本记号 = 旧快照
        monkeypatch.setattr(apply_support, "last_plan", lambda state, pid: stale)
        monkeypatch.setattr(apply_support, "library_layout", lambda state: "")

        got = apply_support.merged_last_plan(SimpleNamespace(config=SimpleNamespace(
            broll_min_sec=1.2, broll_max_sec=4.5)), "prj_x")

        assert got is None

    def test_合格快照照常合并(self, monkeypatch):
        fresh = self._plan(segments=[(0, 30), (30, 120)])
        monkeypatch.setattr(apply_support, "last_plan", lambda state, pid: fresh)
        monkeypatch.setattr(apply_support, "library_layout", lambda state: "")

        got = apply_support.merged_last_plan(SimpleNamespace(config=SimpleNamespace(
            broll_min_sec=1.2, broll_max_sec=4.5)), "prj_x")

        assert got is not None
        assert len(got["segments"]) == 1


class TestSingleSourceConstants:
    def test_pieces_和配置是同一个上限(self):
        from server.infra.config import AppConfig
        from server.domain.video import pieces

        config = AppConfig(projects_dir=Path("."), library_dir=Path("."),
                           output_dir=Path("."))
        assert pieces.PIECE_MAX_SEC == BROLL_MAX_SEC
        assert config.broll_max_sec == BROLL_MAX_SEC
        assert ValidationConfig().max_broll_sec == BROLL_MAX_SEC

    def test_细切上限和成片上限分开(self):
        from server.domain.video.brolls import MAX_BROLL_SEC, DetectionConfig
        from server.infra.config_defaults import DEFAULT_DETECTION
        from server.domain.video import plan_merge

        assert MAX_BROLL_SEC == BROLL_FINE_MAX_SEC
        assert DetectionConfig().max_broll_sec == BROLL_FINE_MAX_SEC
        assert DEFAULT_DETECTION["max_broll_sec"] == BROLL_FINE_MAX_SEC
        assert plan_merge.DEFAULT_MAX_SEGMENT_SEC == BROLL_MAX_SEC
        assert BROLL_FINE_MAX_SEC != BROLL_MAX_SEC


def test_自动合并规则默认上限就是_4点5秒():
    """merge_short_segments 的 max_sec 默认值就是成片上限（4.5），不是另一个数。"""
    assert merge_short_segments.__defaults__[1] == BROLL_MAX_SEC
    # 1 秒 + 4 秒 = 5 秒 > 上限：哪怕有一段短，也不能合并成超长段。
    plan = plan_of(segment(0, 30), segment(30, 150))

    merged = merge_short_segments(plan)["segments"]

    assert len(merged) == 2
