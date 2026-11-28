"""空镜素材帧率和成片不一致时的覆盖测试。

用户报的"一跳一跳"：素材 30fps、成片 25fps，按素材帧数裁 36 帧只有 1.2 秒，
而成片这 36 帧是 1.44 秒，尾巴 6 帧冻在最后一帧。这里守住"先转帧率、再按成片帧数裁"。
"""

from fractions import Fraction

import pytest

from server.infra.render import (
    BaseSpec,
    BrollSpec,
    Canvas,
    GraphError,
    Material,
    RenderPlan,
    build_graph,
)


def plan_of(material: Material, broll: BrollSpec, fps: Fraction = Fraction(25, 1)) -> RenderPlan:
    return RenderPlan(
        canvas=Canvas(width=720, height=1280),
        fps=fps,
        base=BaseSpec(source_index=0, width=720, height=1280,
                      frame_count=1347, start_frame=0, has_audio=True),
        materials={"mat": material},
        brolls=[broll],
    )


def material(frames: int, fps: float = 30.0) -> Material:
    return Material(id="mat", source_index=1, available_frames=frames,
                    width=720, height=1280, fps=fps)


def chain_of(plan: RenderPlan) -> str:
    return build_graph(plan, "base.mp4", {"mat": "mat.mp4"}).filter_complex


def test_先转成片帧率再按成片帧数裁():
    plan = plan_of(material(164, 30.0),
                   BrollSpec(id="br", material_id="mat", start_frame=389, end_frame=425))
    chain = chain_of(plan)
    assert "fps=25" in chain
    assert "trim=end_frame=36" in chain
    assert chain.index("fps=25") < chain.index("trim=end_frame=36")
    assert "loop=" not in chain  # 164 帧 30fps 换算成 25fps 有 137 帧，够 36 帧


def test_素材不够长时按换算后的帧数循环():
    # 12 帧 @30fps = 0.4 秒；25fps 下是 10 帧。要盖 25 帧 → 循环 2 次，size=9
    plan = plan_of(material(12, 30.0),
                   BrollSpec(id="br", material_id="mat", start_frame=0, end_frame=25))
    chain = chain_of(plan)
    assert "loop=loop=2:size=9:start=0" in chain
    assert "trim=end_frame=25" in chain


def test_循环次数按换算后的帧数判断是否超限():
    # 12 帧 @30fps 换算后只有 10 帧，要盖 200 帧 → 循环 19 次，超上限要报错
    plan = plan_of(material(12, 30.0),
                   BrollSpec(id="br", material_id="mat", start_frame=0, end_frame=200))
    with pytest.raises(GraphError) as caught:
        chain_of(plan)
    assert "只有 10 帧" in str(caught.value)


def test_帧率相同不换算():
    plan = plan_of(material(90, 25.0),
                   BrollSpec(id="br", material_id="mat", start_frame=0, end_frame=60))
    chain = chain_of(plan)
    assert "loop=" not in chain
    assert "trim=end_frame=60" in chain
