"""滤镜图的契约测试。

不碰 ffmpeg，毫秒级跑完。盯的是八个坑里"能用字符串断言"的那几个：
eof_action 写错、滤镜链忘了贴输出标签、atrim 用了 start_frame、
标签混进 join 的列表、amix 少了 normalize=0。这些都是不报错的那种错。
"""

from fractions import Fraction

import pytest

from server.infra.render import (
    AssSpec,
    BaseSpec,
    BgmSpec,
    BrollSpec,
    Canvas,
    GraphError,
    Material,
    RenderPlan,
    build_graph,
)

FPS = Fraction(30, 1)


def _plan(materials=None, brolls=None, bgms=None, **base_extra) -> RenderPlan:
    base = {"source_index": 0, "width": 720, "height": 1280, "frame_count": 300,
            "start_frame": 630, "has_audio": True}
    base.update(base_extra)
    return RenderPlan(
        canvas=Canvas(width=720, height=1280),
        fps=FPS,
        base=BaseSpec(**base),
        materials=materials or {"mat": Material(id="mat", source_index=1,
                                                available_frames=150,
                                                width=720, height=1280)},
        brolls=brolls if brolls is not None else [BrollSpec(id="br_1", material_id="mat",
                                                           start_frame=100, end_frame=160)],
        bgms=bgms or [],
    )


def _graph(plan=None, materials=None, bgms=None, base_extra=None):
    plan = plan or _plan(materials, None, bgms, **(base_extra or {}))
    return build_graph(plan, "base.mp4", {"mat": "mat.mp4"})


class TestOverlay:
    def test_必须写_repeat_不能写_endall(self):
        """写 endall 会把主视频砍短（实测 30 帧变 10 帧），整条片子废掉。"""
        text = _graph().filter_complex
        assert "eof_action=repeat" in text
        assert "eof_action=endall" not in text

    def test_区间判定用帧号不用秒(self):
        assert "between(n,100,159)" in _graph().filter_complex

    def test_字幕必须排在空镜之后(self):
        """顺序反了空镜会把字幕盖掉，而画面上看不出问题。"""
        plan = _plan()
        plan.subtitles = AssSpec.of(r"D:\work\sub.ass")
        text = build_graph(plan, "base.mp4", {"mat": "mat.mp4"}).filter_complex
        assert text.index("overlay=") < text.index("ass=sub.ass")

    def test_有字体目录就带上_fontsdir(self):
        """不带的话 libass 退回系统字体，字跟剪映不一样，而且不报错。"""
        plan = _plan()
        plan.subtitles = AssSpec.of(r"D:\work\sub.ass", fontsdir="fonts")
        text = build_graph(plan, "base.mp4", {"mat": "mat.mp4"}).filter_complex
        assert "ass=sub.ass:fontsdir=fonts" in text

    def test_字体目录必须是相对路径(self):
        """绝对路径会被滤镜解析器吃掉反斜杠和盘符冒号（实测三种转义全失败）。"""
        spec = AssSpec.of(r"D:\work\sub.ass", fontsdir="fonts")
        assert ":" not in spec.fontsdir
        assert "\\" not in spec.fontsdir

    def test_没有字体目录就不写_fontsdir(self):
        plan = _plan()
        plan.subtitles = AssSpec.of(r"D:\work\sub.ass")
        text = build_graph(plan, "base.mp4", {"mat": "mat.mp4"}).filter_complex
        assert "fontsdir" not in text


def _bgm(id_: str = "bgm_1", source_index: int = 1, **extra) -> BgmSpec:
    return BgmSpec(id=id_, source_index=source_index, start_frame=0, end_frame=300, **extra)


# BGM 的文件路径按 id 给，跟空镜素材一个规矩
FILES_WITH_BGM = {"mat": "mat.mp4", "bgm_1": "bgm.mp4"}


class TestLabels:
    def test_每条链都得贴输出标签(self):
        """坑 #2：少了输出标签 ffmpeg 不报错，overlay 会静默退化，空镜根本不出现。"""
        graph = _graph()
        for step in graph.readable().splitlines():
            assert step.rstrip().endswith("]"), f"这段链没贴输出标签：{step}"

    def test_标签不许混进_join_的列表(self):
        """坑 #3：asplit 的标签掉进逗号中间会变成 No such filter: ''。"""
        plan = _plan(bgms=[_bgm(ducking=True)])
        text = build_graph(plan, "base.mp4", FILES_WITH_BGM).filter_complex
        assert "asplit=2[voice][duck_src]" in text
        assert "[duck_src][bgm0]" not in text

    def test_闪避要把触发源接进滤镜(self):
        """sidechaincompress 的触发源是第二个输入，得写成前缀 [duck_src]。

        只 append 滤镜名的话 [duck_src] 没人接，ffmpeg 直接报 unconnected 罢工。
        """
        text = build_graph(_plan(bgms=[_bgm(ducking=True)]), "base.mp4",
                           FILES_WITH_BGM).filter_complex
        assert "[duck_src]sidechaincompress=" in text


class TestAudio:
    def test_amix_必须关掉归一化(self):
        """不关的话音量会被莫名其妙压低。"""
        assert "normalize=0" in _graph().filter_complex

    def test_裁剪音频不能用_start_frame(self):
        """atrim 没这个参数，写了直接 Option not found。

        `-ss` 快速定位已默认开（2026-11-13）：它会把起点裁掉改成 seek+残差，
        所以这里显式 seek=None 验旧路径的 audio 链契约。
        """
        text = build_graph(_plan(), "base.mp4", {"mat": "mat.mp4"}, seek=None).filter_complex
        assert "atrim=start=21" in text
        assert "atrim=start_frame" not in text

    def test_没有音轨就不做音频链(self):
        graph = _graph(base_extra={"has_audio": False})
        assert graph.audio_label is None
        assert "amix" not in graph.filter_complex

    def test_有_bgm_就得出音轨(self):
        plan = _plan(bgms=[_bgm()])
        graph = build_graph(plan, "base.mp4", FILES_WITH_BGM)
        assert graph.audio_label == "aout"

    def test_不开闪避就别给原声加_asplit(self):
        """分出来的 [duck_src] 没人接，ffmpeg 会报 output 1 unconnected 罢工。"""
        text = build_graph(_plan(bgms=[_bgm()]), "base.mp4", FILES_WITH_BGM).filter_complex
        assert "asplit" not in text

    def test_开了闪避才分出触发源(self):
        text = build_graph(_plan(bgms=[_bgm(ducking=True)]), "base.mp4",
                           FILES_WITH_BGM).filter_complex
        assert "asplit=2[voice][duck_src]" in text
        assert "sidechaincompress" in text


class TestMaterialChain:
    def test_空镜链强制统一帧率(self):
        """不统一会时序漂移，越到后面越偏。"""
        assert f"fps={float(FPS):g}" in _graph().filter_complex

    def test_素材不够长就循环补足(self):
        materials = {"mat": Material(id="mat", source_index=1, available_frames=40,
                                     width=720, height=1280)}
        graph = _graph(_plan(materials, [BrollSpec(id="br_1", material_id="mat",
                                                   start_frame=0, end_frame=100)], None))
        assert "loop=loop=" in graph.filter_complex

    def test_同一文件不同入点各占一条输入(self):
        """施工单键带上入点之后，两条素材链各用各的入点、输入是同一个文件两条。

        以前按 asset_id 建表，后一条的入点会把前一条盖掉（见 test_plan_from_timeline）。
        """
        materials = {
            "mat@0": Material(id="mat@0", source_index=1, available_frames=150,
                              width=720, height=1280),
            "mat@45": Material(id="mat@45", source_index=2, available_frames=150,
                               width=720, height=1280, start_frame=45),
        }
        plan = _plan(materials, [
            BrollSpec(id="br_a", material_id="mat@0", start_frame=0, end_frame=30),
            BrollSpec(id="br_b", material_id="mat@45", start_frame=40, end_frame=70)])
        graph = build_graph(plan, "base.mp4",
                            {"mat@0": "mat.mp4", "mat@45": "mat.mp4"})

        assert graph.inputs == ["base.mp4", "mat.mp4", "mat.mp4"]
        chains = [step for step in graph.readable().splitlines()
                  if step.startswith(("[1:v]", "[2:v]"))]
        assert "trim=start_frame" not in chains[0]
        assert "trim=start_frame=45" in chains[1]

    def test_素材太短要说人话(self):
        materials = {"mat": Material(id="mat", source_index=1, available_frames=10,
                                     width=720, height=1280)}
        plan = _plan(materials, [BrollSpec(id="br_1", material_id="mat",
                                           start_frame=0, end_frame=200)], None)
        with pytest.raises(GraphError) as err:
            build_graph(plan, "base.mp4", {"mat": "mat.mp4"})
        assert "换一个长一点的素材" in str(err.value)

    def test_空镜超出片长要说人话(self):
        plan = _plan(None, [BrollSpec(id="br_1", material_id="mat",
                                      start_frame=280, end_frame=400)], None)
        with pytest.raises(GraphError) as err:
            build_graph(plan, "base.mp4", {"mat": "mat.mp4"})
        assert "超出了视频长度" in str(err.value)

    def test_素材文件找不到要说人话(self):
        with pytest.raises(GraphError) as err:
            build_graph(_plan(), "base.mp4", {})
        assert "没有给出文件路径" in str(err.value)

    def test_bgm_文件找不到也要说人话(self):
        """兜底成空字符串的话，ffmpeg 会把它当当前目录，报一句看不懂的错。"""
        plan = _plan(bgms=[_bgm(source_index=2)])
        with pytest.raises(GraphError) as err:
            build_graph(plan, "base.mp4", {"mat": "mat.mp4"})
        assert "背景音乐 bgm_1" in str(err.value)

    def test_bgm_路径也按_id_取(self):
        """BGM 的路径给法和空镜素材一个规矩：按 id，不按索引。"""
        plan = _plan(bgms=[_bgm()])
        graph = build_graph(plan, "base.mp4", FILES_WITH_BGM)
        assert graph.inputs == ["base.mp4", "bgm.mp4"]