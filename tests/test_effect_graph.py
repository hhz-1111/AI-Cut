"""整行特效在滤镜图里的那一路：1 个输入 / 行，eof_action=repeat 兜住静止段。"""

from fractions import Fraction

from server.domain.render.effect_models import RowEffectFrameOverlay, RowEffectSpec
from server.domain.render.models import BaseSpec, Canvas, RenderPlan
from server.infra.render.graph import build_graph


def plan_with_effect(frames=None, effects=True):
    overlays = frames if frames is not None else [
        RowEffectFrameOverlay(id="fx_0_0", start_frame=0, end_frame=60,
                              left=0, top=0)]
    return RenderPlan(
        canvas=Canvas(360, 640),
        fps=Fraction(30, 1),
        base=BaseSpec(source_index=0, width=360, height=640, frame_count=60,
                      has_audio=False),
        row_effects=[RowEffectSpec(
            id="fx_0_0", effect_id="gold", text="默认文本", start_frame=0,
            end_frame=60, anim_frames=15, canvas_w=360, canvas_h=640,
            style=None, x=180, y=320, ink_height=40.0)] if effects else [],
        row_effect_frames=overlays,
    )


def test_特效动画段进输入表(self=None):
    graph = build_graph(plan_with_effect(), "base.mp4", {"fx_0_0": "fx.mov"})

    assert graph.inputs == ["base.mp4", "fx.mov"]
    assert "eof_action=repeat" in graph.filter_complex


def test_特效叠加在字幕之后(self=None):
    graph = build_graph(plan_with_effect(), "base.mp4", {"fx_0_0": "fx.mov"})
    text = graph.filter_complex

    assert "[fx0]" in text and "[fxo0]" in text
    # 时间条件用帧号分数写（避免浮点秒舍入多/少一帧），结束帧是半开区间
    assert "between(t,0/30,59/30)" in text
    assert "setpts=PTS-STARTPTS+(0/30)/TB" in text


def test_没有特效时滤镜图不多东西(self=None):
    graph = build_graph(plan_with_effect(frames=[], effects=False),
                        "base.mp4", {})

    assert graph.inputs == ["base.mp4"]
    assert "[fx" not in graph.filter_complex
