"""花字叠层的滤镜图约定（不跑 ffmpeg，只看拼出来的串）。"""

from fractions import Fraction

from server.domain.render.models import HuaziOverlaySpec
from server.infra.render import (
    AssSpec,
    BaseSpec,
    BrollSpec,
    Canvas,
    Material,
    RenderPlan,
    build_graph,
)

FPS = Fraction(30, 1)
HUAZI = HuaziOverlaySpec(
    id="huazi_0", style_id="blue_red", text="今天这个价格",
    start_frame=30, end_frame=60, ink_height=56.0, x=360, y=898,
    canvas_w=720, canvas_h=1280)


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
    plan.huazi_overlays = [HUAZI]
    return plan


def _graph():
    return build_graph(_plan(), "base.mp4",
                       {"mat": "mat.mp4", HUAZI.id: r"D:\cache\huazi\abc.png"})


def test_花字图作为输入排在最后():
    assert _graph().inputs == ["base.mp4", "mat.mp4", r"D:\cache\huazi\abc.png"]


def test_花字叠在字幕之后_不压住普通字幕():
    text = _graph().filter_complex

    # 先烧字幕（ass=），再把花字 PNG 叠上去（[hz0] 那一步）
    assert text.index("ass=sub.ass") < text.index("[hz0]")


def test_花字只在它自己的帧区间显示():
    text = _graph().filter_complex

    assert "between(n,30,59)" in text
    assert "eof_action=repeat" in text


def _animated_plan() -> RenderPlan:
    """带动画的花字行：动画段是帧序列，播完是一张裁切过的定格图。"""
    from server.domain.render.models import HuaziFrameOverlay

    plan = _plan()
    plan.huazi_overlays = [
        HuaziOverlaySpec(
            id="huazi_0_still", style_id="blue_red", text="今天这个价格",
            start_frame=45, end_frame=60, ink_height=56.0, x=360, y=898,
            canvas_w=720, canvas_h=1280, left=120, top=810)]
    plan.huazi_frames = [
        HuaziFrameOverlay(id="huazi_0_anim", start_frame=30, end_frame=45,
                          left=120, top=810)]
    return plan


def _animated_graph():
    plan = _animated_plan()
    return build_graph(plan, "base.mp4", {
        "mat": "mat.mp4",
        "huazi_0_still": r"D:\cache\huazi\still.png",
        "huazi_0_anim": r"D:\cache\huazi\seq.mov",
    })


def test_带动画的花字帧序列也进输入表():
    assert r"D:\cache\huazi\seq.mov" in _animated_graph().inputs


def test_花字动画段按时段叠_静止段按裁切位置叠():
    text = _animated_graph().filter_complex

    assert "setpts=PTS-STARTPTS+1.0/TB" in text, "动画段要按开始时间平移"
    assert "overlay=120:810" in text, "定格图要按裁切位置放，不能贴 0:0"
    assert "between(t,1.0,1.5)" in text, "动画段只在入场那几秒显示"


def test_花字图保留透明通道():
    assert "format=rgba" in _graph().filter_complex


def test_没有花字时滤镜图一个字都不多():
    plan = _plan()
    plan.huazi_overlays = []

    text = build_graph(plan, "base.mp4", {"mat": "mat.mp4"}).filter_complex

    assert "format=rgba,setsar=1[hz" not in text
