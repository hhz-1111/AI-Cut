"""原片剪辑（clips）模型 + 渲染链的单测（不跑 ffmpeg）。

盯四件事：
  1. 老工程没有 clips 时自动补一条，补出来的就是原来那段连续源片；
  2. 成片帧 ↔ 源片位置的查表，多段边界不能差一帧；
  3. 源片首尾相接的相邻片段要合并 —— 没真正下刀的地方还能走老路径；
  4. 有切点时滤镜图是 trim+concat（视频、音频各一条），没切点还是老滤镜串。
"""

from fractions import Fraction

import pytest

from golden.timeline_fixture import convert as _convert
from golden.timeline_fixture import timeline as _timeline
from server.domain.render.models import BaseSpec, Canvas, RenderPlan
from server.domain.render.plan_from_timeline import _source_range
from server.domain.timeline.clips import (
    Clip,
    ClipError,
    ClipGapError,
    check_clips,
    check_source_bounds,
    clips_of,
    crop_clips,
    frames_of,
    has_cuts,
    merge_clips,
    removed_ranges,
    source_frame_of,
)
from server.infra.render import fast_seek
from server.infra.render.graph import build_graph

FPS = Fraction(30, 1)


def _two_clips() -> list[Clip]:
    """成片 0~540 帧 = 源片 0~300 + 源片 420~660（中间删了 120 帧）。"""
    return [Clip(0, 300, 0, 300), Clip(300, 540, 420, 660)]


def _plan(clips=(), frame_count: int = 540, start: int = 0,
          source_fps: float = 0.0) -> RenderPlan:
    return RenderPlan(
        canvas=Canvas(width=720, height=1280), fps=FPS,
        base=BaseSpec(source_index=0, width=720, height=1280,
                      frame_count=frame_count, start_frame=start, has_audio=True,
                      source_fps=source_fps, clips=tuple(clips)))


class Test老工程补全:
    def test_有out_frame就按它补(self):
        assert clips_of({"in_frame": 630, "out_frame": 1230}, 600) == [
            Clip(0, 600, 630, 1230)]

    def test_没out_frame按成片时长补(self):
        assert clips_of({"in_frame": 100}, 600) == [Clip(0, 600, 100, 700)]

    def test_时间轴的clips不写回base(self):
        timeline = _timeline(base={"asset_id": "ast_base", "in_frame": 630,
                                   "out_frame": 1230})

        assert timeline.clips() == [Clip(0, 600, 630, 1230)]
        assert "clips" not in timeline.base


class Test查表:
    def test_成片帧到源片位置(self):
        clips = _two_clips()

        assert source_frame_of(clips, 0) == 0
        assert source_frame_of(clips, 299) == 299
        assert source_frame_of(clips, 300) == 420
        assert source_frame_of(clips, 539) == 659

    def test_多段边界不重叠(self):
        clips = _two_clips()

        assert clips[0].covers(299) and not clips[0].covers(300)
        assert clips[1].covers(300) and not clips[1].covers(540)

    def test_超出成片长度要报(self):
        with pytest.raises(ClipError, match="不在任何片段里"):
            source_frame_of(_two_clips(), 540)

    def test_成片总帧数是最后一段终点(self):
        assert frames_of(_two_clips()) == 540
        assert frames_of([]) == 0

    def test_有没有切点(self):
        assert not has_cuts(_two_clips()[:1])
        assert has_cuts(_two_clips())


class Test切点合并:
    def test_源片相接的相邻片段并成一段(self):
        split = [Clip(0, 300, 0, 300), Clip(300, 600, 300, 600)]

        assert merge_clips(split) == [Clip(0, 600, 0, 600)]

    def test_源片不相接的不能并(self):
        clips = _two_clips()

        assert merge_clips(clips) == clips

    def test_读的时候自动合并_所以能走老路径(self):
        base = {"asset_id": "ast_base", "clips": [
            {"timeline_start": 0, "timeline_end": 300, "source_in": 0, "source_out": 300},
            {"timeline_start": 300, "timeline_end": 600, "source_in": 300,
             "source_out": 600},
        ]}

        assert clips_of(base, 600) == [Clip(0, 600, 0, 600)]


class Test校验:
    def test_空片段表(self):
        with pytest.raises(ClipError, match="片段表是空的"):
            check_clips([])

    def test_第一段不从0开始(self):
        with pytest.raises(ClipGapError, match="磁吸开"):
            check_clips([Clip(10, 300, 0, 290)])

    def test_中间留空档(self):
        """磁吸关（原地留空）二期不支持，接口要按 400 拒掉。"""
        with pytest.raises(ClipGapError, match="不能留空档"):
            check_clips([Clip(0, 300, 0, 300), Clip(420, 600, 420, 600)])

    def test_起止反了(self):
        with pytest.raises(ClipError, match="起止反了"):
            check_clips([Clip(0, 0, 0, 10)])

    def test_剪到源片外面(self):
        with pytest.raises(ClipError, match="源片一共只有"):
            check_source_bounds(_two_clips(), 600)


class Test删了哪些帧:
    def test_删中段(self):
        old = [Clip(0, 900, 0, 900)]

        assert removed_ranges(old, _two_clips()) == [(300, 420), (660, 900)]

    def test_剪掉片头(self):
        old = [Clip(0, 900, 0, 900)]

        assert removed_ranges(old, [Clip(0, 600, 300, 900)]) == [(0, 300)]

    def test_剪掉片尾(self):
        old = [Clip(0, 900, 0, 900)]

        assert removed_ranges(old, [Clip(0, 600, 0, 600)]) == [(600, 900)]

    def test_没剪就是空(self):
        old = [Clip(0, 900, 0, 900)]

        assert removed_ranges(old, [Clip(0, 900, 0, 900)]) == []

    def test_合并下一段不算删(self):
        """拆了又合：源片相接，字幕不该被当成"后面没跟着动"。"""
        old = [Clip(0, 300, 0, 300), Clip(300, 600, 300, 600)]

        assert removed_ranges(old, [Clip(0, 600, 0, 600)]) == []

    def test_对不上源片要报(self):
        with pytest.raises(ClipError, match="对不上源片"):
            removed_ranges([Clip(0, 300, 0, 300)], [Clip(0, 300, 500, 800)])


class Test分段裁剪:
    def test_跨两段裁并重基(self):
        cropped = crop_clips(_two_clips(), 150, 400)

        assert cropped == [Clip(0, 150, 150, 300), Clip(150, 250, 420, 520)]
        assert frames_of(cropped) == 250

    def test_段外全丢掉(self):
        assert crop_clips(_two_clips(), 600, 700) == []


class Test施工单:
    def test_有切点时施工单带片段表(self, tmp_path):
        base = {"asset_id": "ast_base", "clips": [
            {"timeline_start": 0, "timeline_end": 300, "source_in": 0, "source_out": 300},
            {"timeline_start": 300, "timeline_end": 540, "source_in": 420,
             "source_out": 660},
        ]}
        result = _convert(_timeline(base=base, duration_frames=540), tmp_path)

        assert result.plan.base.clips == tuple(_two_clips())
        assert result.plan.base.frame_count == 540
        assert result.plan.base.start_frame == 0

    def test_一段片段走老路径的起点和帧数(self):
        start, frame_count, clips = _source_range(
            {"asset_id": "ast_base", "clips": [
                {"timeline_start": 0, "timeline_end": 300, "source_in": 120,
                 "source_out": 420}]}, 300)

        assert (start, frame_count, clips) == (120, 300, ())

    def test_老工程还是老算法(self):
        start, frame_count, clips = _source_range(
            {"in_frame": 630, "out_frame": 1230}, 600)

        assert (start, frame_count, clips) == (630, 600, ())


class Test滤镜图:
    def test_有切点走trim加concat(self):
        graph = build_graph(_plan(_two_clips()), "base.mp4", {})

        assert "[0:v]trim=end_frame=300,setpts=PTS-STARTPTS[vc0]" in \
            graph.filter_complex
        assert "[0:v]trim=start_frame=420:end_frame=660,setpts=PTS-STARTPTS[vc1]" \
            in graph.filter_complex
        assert "[vc0][vc1]concat=n=2:v=1:a=0[vc]" in graph.filter_complex

    def test_没切点还是老滤镜串(self):
        graph = build_graph(_plan(frame_count=300, start=630), "base.mp4", {},
                            seek=None)

        assert "concat" not in graph.filter_complex
        assert graph.filter_complex.startswith(
            "[0:v]trim=start_frame=630:end_frame=930,setpts=PTS-STARTPTS,")

    def test_原声也分段裁再concat(self):
        graph = build_graph(_plan(_two_clips()), "base.mp4", {})

        assert "[0:a]atrim=duration=10,asetpts=PTS-STARTPTS[ac0]" in \
            graph.filter_complex
        assert "[0:a]atrim=start=14:duration=8,asetpts=PTS-STARTPTS[ac1]" in \
            graph.filter_complex
        assert "[ac0][ac1]concat=n=2:v=0:a=1[ac]" in graph.filter_complex
        assert graph.filter_complex.count("loudnorm") == 1

    def test_有切点时快进退回旧路(self):
        """一次 `-ss` 只能跳一个点；多段 trim+concat 跳不了，必须退回旧路。"""
        plan = _plan(_two_clips(), frame_count=540, start=630)

        assert fast_seek.plan_for(plan, env={fast_seek.FLAG_ENV: "1"}) is None
