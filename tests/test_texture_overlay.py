"""粒子贴图 overlay 的滤镜图约定（不跑 ffmpeg）。"""

from fractions import Fraction

from server.infra.render import (
    AssSpec,
    BaseSpec,
    BrollSpec,
    Canvas,
    Material,
    RenderPlan,
    TextureOverlaySpec,
    build_graph,
)

FPS = Fraction(30, 1)
OVERLAY = TextureOverlaySpec(
    id="tex_99_0", texture="gold", pattern="LZ_%05d.png", sequence_frames=213,
    start_frame=30, end_frame=51, x=100, y=500, width=360, height=360)


def _plan() -> RenderPlan:
    plan = RenderPlan(
        canvas=Canvas(width=720, height=1280),
        fps=FPS,
        base=BaseSpec(source_index=0, width=720, height=1280,
                      frame_count=300, start_frame=0),
        materials={"mat": Material(id="mat", source_index=1,
                                   available_frames=300, width=720, height=1280)},
        brolls=[BrollSpec(id="br_1", material_id="mat",
                          start_frame=10, end_frame=60)],
        subtitles=AssSpec.of(r"D:\work\sub.ass"),
    )
    plan.texture_overlays = [OVERLAY]
    return plan


def _graph():
    return build_graph(_plan(), "base.mp4", {"mat": "mat.mp4", OVERLAY.id: "tex.mov"})


def test_贴图作为额外输入排最后():
    graph = _graph()

    assert graph.inputs == ["base.mp4", "mat.mp4", "tex.mov"]


def test_贴图在字幕下面_不压住白字():
    text = _graph().filter_complex

    assert text.index("overlay=100:500") < text.index("ass=sub.ass")


def test_贴图只在动画时间段显示():
    text = _graph().filter_complex

    assert "setpts=PTS-STARTPTS+1/TB" in text       # 第 30 帧 = 1 秒
    assert "between(t,1,1.7)" in text                # 第 51 帧 = 1.7 秒
    assert "eof_action=pass" in text


def test_贴图带alpha通道():
    assert "format=rgba" in _graph().filter_complex
