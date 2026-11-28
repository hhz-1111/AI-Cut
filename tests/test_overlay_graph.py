"""角标叠加的滤镜图契约：不跑 ffmpeg，只验拼出来的串对不对。

这里守的是最容易静默出错的三件事：输入下标、只在空镜区间显示、每一段链都有输出标签。
"""

from fractions import Fraction

from server.domain.render.models import (
    AssSpec,
    BaseSpec,
    BrollSpec,
    Canvas,
    Material,
    OverlaySpec,
    RenderPlan,
)
from server.infra.render import build_graph


def _plan(overlays=None) -> RenderPlan:
    return RenderPlan(
        canvas=Canvas(width=360, height=640),
        fps=Fraction(30, 1),
        base=BaseSpec(source_index=0, width=360, height=640,
                      frame_count=42, start_frame=0, has_audio=False),
        materials={"mat": Material(id="mat", source_index=1, available_frames=90,
                                   width=360, height=640)},
        brolls=[BrollSpec(id="br", material_id="mat", start_frame=10, end_frame=20)],
        overlays=overlays or [],
    )


def _graph(plan):
    return build_graph(plan, "base.mp4", {"mat": "mat.mp4", "logo": "logo.png"})


class TestOverlayGraph:
    def test_没开角标时滤镜图跟以前一样(self):
        graph = _graph(_plan())

        assert graph.video_label == "v1"
        assert "format=rgba" not in graph.filter_complex

    def test_角标图排成最后一个输入(self):
        graph = _graph(_plan([OverlaySpec(id="logo", source_index=2)]))

        assert graph.inputs == ["base.mp4", "mat.mp4", "logo.png"]

    def test_角标只叠在空镜区间(self):
        graph = _graph(_plan([OverlaySpec(id="logo", source_index=2)]))

        assert "overlay=0:0:enable='between(n,10,19)':eof_action=repeat[vo0]" \
            in graph.filter_complex

    def test_角标保留透明通道并缩到画布(self):
        graph = _graph(_plan([OverlaySpec(id="logo", source_index=2)]))

        assert "scale=360:640:flags=lanczos,format=rgba,setsar=1[ov0]" \
            in graph.filter_complex

    def test_角标压在字幕之上(self):
        plan = _plan([OverlaySpec(id="logo", source_index=2)])
        plan = RenderPlan(canvas=plan.canvas, fps=plan.fps, base=plan.base,
                          materials=plan.materials, brolls=plan.brolls,
                          subtitles=AssSpec(filename="sub.ass"),
                          overlays=plan.overlays)
        graph = build_graph(plan, "base.mp4", {"mat": "mat.mp4", "logo": "logo.png"})

        assert graph.video_label == "vo0"
        assert graph.filter_complex.index("ass=") < graph.filter_complex.index("format=rgba")

    def test_多个角标串成一条链(self):
        plan = _plan([OverlaySpec(id="logo", source_index=2),
                      OverlaySpec(id="warning_tencent", source_index=3)])
        graph = build_graph(plan, "base.mp4",
                            {"mat": "mat.mp4", "logo": "logo.png",
                             "warning_tencent": "warn.png"})

        assert graph.video_label == "vo1"
        assert "format=rgba,setsar=1[ov1]" in graph.filter_complex

    def test_没有空镜时角标会被跳过(self):
        plan = _plan([OverlaySpec(id="logo", source_index=2)])
        plan = RenderPlan(canvas=plan.canvas, fps=plan.fps, base=plan.base,
                          materials=plan.materials, brolls=[], overlays=plan.overlays)
        graph = build_graph(plan, "base.mp4", {"mat": "mat.mp4", "logo": "logo.png"})

        assert graph.video_label == "v_base"
        assert "enable='between" not in graph.filter_complex
