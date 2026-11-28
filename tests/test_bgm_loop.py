"""短 BGM 循环：plan 层把一条音轨展开成首尾相接的几段，滤镜图里每段各带 adelay 偏移。

为什么这样实现：渲染层一条 BGM 只认一段（[BgmSpec]），在 plan 层展开就不用动
`infra/render/audio.py` 的混音骨架（二期要改它）。这里不碰 ffmpeg，毫秒级；
真渲染的听感/时长由 tests/test_bgm_loop_render.py 守。
"""

from fractions import Fraction

from server.domain.render.assets import MediaDetails
from server.domain.render.models import BaseSpec, Canvas, RenderPlan
from server.domain.render.plan_bgm import bgm_specs
from server.domain.timeline.models import Timeline
from server.domain.timeline.timecode import frame_to_sec
from server.infra.render import build_graph

FPS = Fraction(30, 1)
#: 成片 300 帧 = 10 秒，BGM 素材只有 2 秒（60 帧）。
TRACK_FRAMES = 300
MATERIAL_FRAMES = 60
#: 素材帧数取探测值下界：(60-0.5)/30*30 取整 = 59，所以每段 59 帧。
SEGMENT = 59


def _timeline(**track) -> Timeline:
    return Timeline.from_dict({
        "project_id": "prj_test", "fps": "30", "duration_frames": TRACK_FRAMES,
        "audio_tracks": [{"id": "bgm_1", "kind": "bgm", "asset_id": "ast_bgm",
                          "start_frame": 0, "end_frame": TRACK_FRAMES, **track}],
    })


def _details(frame_count: int = MATERIAL_FRAMES) -> MediaDetails:
    return MediaDetails(width=0, height=0, frame_count=frame_count,
                        has_audio=True, has_video=False, fps="30")


def specs_of(timeline: Timeline, frame_count: int = MATERIAL_FRAMES):
    return bgm_specs(timeline, lambda asset_id: 1,
                     lambda asset_id: _details(frame_count))


class TestPlanExpansion:
    """plan 层的展开结果：段界、淡入淡出、素材起点。"""

    def test_短素材循环展开成首尾相接(self):
        specs = specs_of(_timeline(loop=True))

        assert [spec.start_frame for spec in specs] == [0, 59, 118, 177, 236, 295]
        assert [spec.end_frame for spec in specs] == [59, 118, 177, 236, 295, 300]
        assert [spec.id for spec in specs] == ["bgm_1"] * 6, "每段都还是同一条音轨"

    def test_每段都从素材头开始(self):
        specs = specs_of(_timeline(loop=True))

        assert all(spec.trim_start_frame == 0 for spec in specs)

    def test_淡入只给第一段_淡出只给最后一段(self):
        specs = specs_of(_timeline(loop=True, fade_in_frames=15, fade_out_frames=20))

        assert [spec.fade_in_frames for spec in specs] == [15, 0, 0, 0, 0, 0]
        assert [spec.fade_out_frames for spec in specs] == [0, 0, 0, 0, 0, 20]

    def test_增益每段都带着(self):
        specs = specs_of(_timeline(loop=True, gain_db=-12.0))

        assert all(spec.gain_db == -12.0 for spec in specs)

    def test_段渲染的素材起点只影响第一段(self):
        """段渲染从 BGM 中间开始时，第一段不能再播满一个素材长度。"""
        specs = specs_of(_timeline(loop=True, trim_start_frame=10))

        assert specs[0].trim_start_frame == 10
        assert specs[0].end_frame == 49, "第一段要扣掉 trim_start（59-10）"
        assert all(spec.trim_start_frame == 0 for spec in specs[1:])

    def test_没开循环就一条(self):
        specs = specs_of(_timeline())

        assert len(specs) == 1
        assert (specs[0].start_frame, specs[0].end_frame) == (0, TRACK_FRAMES)

    def test_素材够长就不展开(self):
        specs = specs_of(_timeline(loop=True), frame_count=TRACK_FRAMES * 2)

        assert len(specs) == 1

    def test_开了闪避不展开(self):
        """闪避的触发源只有一条 [duck_src]，拆多段会被重复消费，ffmpeg 直接罢工。"""
        specs = specs_of(_timeline(loop=True, ducking={"enabled": True}))

        assert len(specs) == 1


class TestGraphOffsets:
    """展开后的施工单进滤镜图：每段各占一个输入链，用 adelay 放到自己的位置。"""

    def _graph(self, **track):
        specs = specs_of(_timeline(loop=True, **track))
        plan = RenderPlan(
            canvas=Canvas(width=720, height=1280),
            fps=FPS,
            base=BaseSpec(source_index=0, width=720, height=1280,
                          frame_count=TRACK_FRAMES, start_frame=0, has_audio=True),
            bgms=specs,
        )
        return build_graph(plan, "base.mp4", {"bgm_1": "bgm.mp3"}, seek=None)

    def test_第二段起才有_adelay_偏移(self):
        text = self._graph().filter_complex
        starts = [59, 118, 177, 236, 295]

        for frame in starts:
            delay_ms = round(float(frame_to_sec(frame, FPS)) * 1000)
            assert f"adelay=delays={delay_ms}:all=1" in text, f"第 {frame} 帧那段没放回位置"

    def test_第一段不加_adelay(self):
        text = self._graph().filter_complex

        assert text.count("adelay=") == 5, "第一段从 0 开始，不该加延迟"

    def test_每段各占一个混音输入(self):
        text = self._graph().filter_complex

        assert "amix=inputs=7" in text, "原声 + 6 段循环 BGM"
        assert "normalize=0" in text, "amix 不加 normalize=0 会把音量压低"

    def test_每段有自己的输出标签(self):
        text = self._graph().filter_complex

        for index in range(6):
            assert f"[bgm{index}]" in text

    def test_最后一段按剩余帧数裁(self):
        text = self._graph().filter_complex

        assert "atrim=duration=0.166667" in text, "最后一段只剩 5 帧"
        assert "atrim=duration=1.966667" in text, "其余每段 59 帧"

    def test_不循环时还是老图(self):
        specs = specs_of(_timeline())
        plan = RenderPlan(
            canvas=Canvas(width=720, height=1280),
            fps=FPS,
            base=BaseSpec(source_index=0, width=720, height=1280,
                          frame_count=TRACK_FRAMES, start_frame=0, has_audio=True),
            bgms=specs,
        )
        text = build_graph(plan, "base.mp4", {"bgm_1": "bgm.mp3"}, seek=None).filter_complex

        assert "amix=inputs=2" in text
        assert "adelay=" not in text
