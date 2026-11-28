"""分段渲染的时间轴裁剪：帧号重基、半开区间、BGM 中间开始。"""

import pytest
from fractions import Fraction

from server.domain.render.models import BaseSpec, BgmSpec, Canvas, RenderPlan
from server.domain.timeline.models import Timeline
from server.domain.timeline.segment import SegmentError, crop_timeline
from server.infra.render.audio import build_audio_chain


def timeline() -> Timeline:
    return Timeline.from_dict({
        "schema_version": "2.0",
        "project_id": "p1",
        "fps": "30",
        "duration_frames": 300,
        "canvas": {"w": 720, "h": 1280},
        "base": {"asset_id": "base", "in_frame": 100, "out_frame": 400},
        "brolls": [
            {"id": "before", "start_frame": 10, "end_frame": 80,
             "asset": {"asset_id": "a", "src_in_frame": 5}},
            {"id": "inside", "start_frame": 50, "end_frame": 150,
             "asset": {"asset_id": "b", "src_in_frame": 7},
             "transition_in": {"name": "fade"}, "transition_out": {"name": "slide"}},
            {"id": "cross_end", "start_frame": 150, "end_frame": 250,
             "asset": {"asset_id": "c"}, "transition_out": {"name": "fade"}},
            {"id": "after", "start_frame": 260, "end_frame": 300,
             "asset": {"asset_id": "d"}},
        ],
        "subtitles": {"enabled": True, "lines": [
            {"id": "s0", "start_frame": 10, "end_frame": 50, "text": "前"},
            {"id": "s1", "start_frame": 80, "end_frame": 120, "text": "跨起点"},
            {"id": "s2", "start_frame": 150, "end_frame": 260, "text": "跨终点"},
        ]},
        "audio_tracks": [
            {"id": "bgm0", "kind": "bgm", "asset_id": "m", "start_frame": 0,
             "end_frame": 300},
            {"id": "bgm1", "kind": "bgm", "asset_id": "n", "start_frame": 150,
             "end_frame": 180},
            {"id": "bgm2", "kind": "bgm", "asset_id": "o", "start_frame": 260,
             "end_frame": 300},
        ],
    })


class TestCropTimeline:
    def test_基线和字幕重基(self):
        cut = crop_timeline(timeline(), 100, 200)

        assert cut.duration_frames == 100
        assert cut.base["in_frame"] == 200
        assert cut.base["out_frame"] == 300
        assert [line["id"] for line in cut.subtitles["lines"]] == ["s1", "s2"]
        assert cut.subtitles["lines"][0]["start_frame"] == 0
        assert cut.subtitles["lines"][0]["end_frame"] == 20
        assert cut.subtitles["lines"][1]["start_frame"] == 50
        assert cut.subtitles["lines"][1]["end_frame"] == 100

    def test_空镜裁剪和素材偏移(self):
        cut = crop_timeline(timeline(), 100, 200)
        inside = {b.id: b for b in cut.brolls}

        assert set(inside) == {"inside", "cross_end"}
        assert (inside["inside"].start_frame, inside["inside"].end_frame) == (0, 50)
        # 从空镜第 50 帧开始，素材也要往后挪 50 帧
        assert inside["inside"].asset["src_in_frame"] == 57
        assert inside["inside"].transition_in == {}
        # 空镜在片段内就结束了（150 < 200），出场转场还在；只有被片段终点切掉的才清。
        assert inside["inside"].transition_out == {"name": "slide"}
        assert (inside["cross_end"].start_frame, inside["cross_end"].end_frame) == (50, 100)
        assert inside["cross_end"].transition_out == {}

    def test_BGM中间开始记素材偏移(self):
        cut = crop_timeline(timeline(), 100, 200)
        tracks = {track.id: track for track in cut.audio_tracks}

        assert set(tracks) == {"bgm0", "bgm1"}
        assert (tracks["bgm0"].start_frame, tracks["bgm0"].end_frame) == (0, 100)
        assert tracks["bgm0"].trim_start_frame == 100
        assert (tracks["bgm1"].start_frame, tracks["bgm1"].end_frame) == (50, 80)
        assert tracks["bgm1"].trim_start_frame == 0

    def test_片段范围不对给中文错误(self):
        with pytest.raises(SegmentError, match="片段范围不对"):
            crop_timeline(timeline(), 200, 200)
        with pytest.raises(SegmentError, match="片段范围不对"):
            crop_timeline(timeline(), 0, 301)


def test_BGM从中间开始_用atrim和adelay():
    plan = RenderPlan(
        canvas=Canvas(360, 640),
        fps=Fraction(30),
        base=BaseSpec(source_index=0, width=360, height=640,
                      frame_count=100, has_audio=False),
        bgms=[BgmSpec(id="bgm", source_index=1, start_frame=20, end_frame=50,
                      trim_start_frame=10)],
    )
    steps: list[str] = []
    chain = build_audio_chain(plan, steps)
    text = ";\n".join(steps)

    assert chain == "aout"
    assert "atrim=start=0.333333:duration=1" in text
    assert "adelay=delays=667:all=1" in text
    assert "normalize=0" in text
