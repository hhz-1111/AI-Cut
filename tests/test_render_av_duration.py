"""出片的音画时长：视频帧数、音频时长、容器时长都必须等于时间轴帧数。

T-08.5 的验收口径是「都等于 frame_count/fps（±1 帧）」
（docs/UPGRADE_BACKLOG_2026-11.md）。±1 帧不是随手放宽的：

  · 视频帧数：`trim=end_frame` + 输出 `-t` 两道保险，实际通常精确相等；
    但 `-t` 按秒给，30fps 下 1/30 秒除不尽，留 1 帧吸收帧边界上的取整。
  · 音频时长：AAC 一帧 1024 采样 = 21.3ms（48kHz），编码器会在尾部补一个完整帧，
    ffprobe 量到的音频流最多比视频多 21.3ms —— 仍小于 1 帧（33.3ms）。
  · 容器时长取音视频里较长的那路，所以也只可能因为这条尾巴多出 <1 帧。

给 0 会被编码器的尾巴误伤；给 2 帧就盖不住「只裁视频没裁音频」那种真正的 bug ——
源片比成片长时音轨会跑到源片 EOF，差的是几十上百帧，远大于 2 帧。

真渲染用例（要 ffmpeg）。想跑快点：pytest -m "not render"
"""

import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import pytest

from golden import clip_factory as clips
from golden.pixel import frame_shows
from server.infra.media import find_ffprobe, probe
from server.infra.render import (
    BaseSpec,
    BgmSpec,
    BrollSpec,
    Canvas,
    Material,
    RenderPlan,
    build_graph,
    render,
)

FPS = Fraction(30, 1)
CANVAS = (360, 640)
#: 成片帧数（5 秒）。所有断言都以它为准。
OUT_FRAMES = 150
#: 模式 A 的起点：源片前面那段不要。裁尾用例从第 108 帧起取 150 帧。
SKIP_FRAMES = 108
#: 源片造得比成片长，专门覆盖 trim/atrim 的「裁尾」路径。
SOURCE_FRAMES = 400
#: BGM 从第 10 帧开始，逼出 adelay 那条分支（start_frame>0）。
BGM_START = 10

#: 相邻空镜：两段首尾相接，用来验半开区间 [start, end)。
BROLL_A = (10, 20)
BROLL_B = (20, 30)
PAIR_FRAMES = 40

pytestmark = pytest.mark.render


@dataclass(frozen=True)
class Case:
    """一组要覆盖的裁剪 / BGM 组合。"""

    name: str
    #: 源片比成片长、要两头裁；False 表示源片长度就等于成片长度（不裁）。
    trim: bool
    with_bgm: bool


CASES = (
    Case("only_voice_no_trim", trim=False, with_bgm=False),
    Case("only_voice_trim", trim=True, with_bgm=False),
    Case("voice_bgm_no_trim", trim=False, with_bgm=True),
    Case("voice_bgm_trim", trim=True, with_bgm=True),
)


def _one_frame_sec() -> float:
    return float(1 / FPS)


def _expected_sec() -> float:
    return OUT_FRAMES / float(FPS)


@pytest.fixture(scope="module")
def sources(tmp_path_factory, encoder) -> dict[str, Path]:
    """短源片（不裁）、长源片（裁尾）、BGM 各一条。

    分开造是因为「不裁尾」要求源片长度恰好等于成片长度 —— 拿长源片渲，
    trim=end_frame 就不是空操作了，测不到不裁尾那条路。
    """
    folder = tmp_path_factory.mktemp("av_duration")
    return {
        "short": clips.make_base(folder / "short.mp4", OUT_FRAMES, encoder),
        "long": clips.make_base(folder / "long.mp4", SOURCE_FRAMES, encoder),
        "bgm": clips.make_bgm(folder / "bgm.mp4", SOURCE_FRAMES, encoder),
    }


def _plan_of(case: Case) -> RenderPlan:
    start_frame = SKIP_FRAMES if case.trim else 0
    bgms = []
    if case.with_bgm:
        bgms = [BgmSpec(id="bgm", source_index=1, start_frame=BGM_START,
                        end_frame=OUT_FRAMES)]
    return RenderPlan(
        canvas=Canvas(width=CANVAS[0], height=CANVAS[1]),
        fps=FPS,
        base=BaseSpec(source_index=0, width=CANVAS[0], height=CANVAS[1],
                      frame_count=OUT_FRAMES, start_frame=start_frame,
                      has_audio=True),
        bgms=bgms,
    )


@pytest.fixture(scope="module", params=CASES, ids=[case.name for case in CASES])
def rendered(request, sources, tmp_path_factory, encoder) -> Path:
    """真渲一组片。四种情形各渲一次，组内的用例共用。"""
    case = request.param
    base = sources["long"] if case.trim else sources["short"]
    files = {"base": base}
    if case.with_bgm:
        files["bgm"] = sources["bgm"]
    target = tmp_path_factory.mktemp(f"out_{case.name}") / "output.mp4"
    return render(build_graph(_plan_of(case), str(base), files), target,
                  total_frames=OUT_FRAMES, fps=float(FPS),
                  encoder=encoder.name).output


@pytest.fixture(scope="module")
def facts(rendered) -> dict:
    """成片的真实度量。探一次给整组用例用，别每条断言都重跑 ffprobe。"""
    info = probe(rendered)
    assert info.video is not None, "成片里没有视频流"
    return {
        "frames": _counted_frames(rendered),
        "video_sec": info.video.duration_sec,
        "audio_sec": info.audio.duration_sec if info.audio else None,
        "container_sec": info.container.duration_sec,
    }


def _counted_frames(path: Path) -> int:
    """实际解出来的帧数。

    不用 ffprobe 的 nb_frames：那是容器声明值，裁尾没生效时它也可能写着对的数。
    """
    command = [str(find_ffprobe()), "-v", "error", "-select_streams", "v:0",
               "-count_frames", "-show_entries", "stream=nb_read_frames",
               "-of", "csv=p=0", str(path)]
    result = subprocess.run(command, capture_output=True, check=True)
    return int(result.stdout.decode().strip())


def _assert_sec_close(what: str, actual: float, expected: float) -> None:
    tolerance = _one_frame_sec()
    assert abs(actual - expected) <= tolerance, (
        f"{what} {actual:.3f}s，应该 {expected:.3f}s（±{tolerance:.3f}s = 1 帧）")


class TestAvDuration:
    """时长以时间轴为准。防的是：视频裁了尾巴、音频没裁，容器被音轨拖长。"""

    def test_实际帧数对得上时间轴(self, facts):
        assert abs(facts["frames"] - OUT_FRAMES) <= 1, (
            f"成片 {facts['frames']} 帧，时间轴 {OUT_FRAMES} 帧，差超过 1 帧")

    def test_视频流时长对得上(self, facts):
        _assert_sec_close("视频流时长", facts["video_sec"], _expected_sec())

    def test_音频流时长对得上(self, facts):
        assert facts["audio_sec"] is not None, "成片没有音轨 —— 原声被丢了"
        _assert_sec_close("音频流时长", facts["audio_sec"], _expected_sec())

    def test_容器时长对得上(self, facts):
        _assert_sec_close("容器时长", facts["container_sec"], _expected_sec())


@pytest.fixture(scope="module")
def adjacent_broll(tmp_path_factory, encoder) -> Path:
    """两段相邻空镜 [10,20) + [20,30)，素材颜色不同，好认边界。

    颜色必须不同：同一段素材的话，区间差一帧在屏幕上看不出来。
    """
    folder = tmp_path_factory.mktemp("adjacent")
    base = clips.make_base(folder / "base.mp4", PAIR_FRAMES, encoder, tone_hz=0)
    first = clips.make_material(folder / "first.mp4", 30, encoder)
    second = clips.make_solid(folder / "second.mp4", clips.MATERIAL_COLOR_2, 30, encoder)
    plan = RenderPlan(
        canvas=Canvas(width=CANVAS[0], height=CANVAS[1]),
        fps=FPS,
        base=BaseSpec(source_index=0, width=CANVAS[0], height=CANVAS[1],
                      frame_count=PAIR_FRAMES, start_frame=0, has_audio=False),
        materials={
            "mat_a": Material(id="mat_a", source_index=1, available_frames=30,
                              width=CANVAS[0], height=CANVAS[1]),
            "mat_b": Material(id="mat_b", source_index=2, available_frames=30,
                              width=CANVAS[0], height=CANVAS[1]),
        },
        brolls=[
            BrollSpec(id="br_a", material_id="mat_a",
                      start_frame=BROLL_A[0], end_frame=BROLL_A[1]),
            BrollSpec(id="br_b", material_id="mat_b",
                      start_frame=BROLL_B[0], end_frame=BROLL_B[1]),
        ],
    )
    files = {"mat_a": str(first), "mat_b": str(second)}
    return render(build_graph(plan, str(base), files), folder / "out.mp4",
                  total_frames=PAIR_FRAMES, fps=float(FPS),
                  encoder=encoder.name).output


class TestBrollHalfOpen:
    """空镜是半开区间 [start, end)（AGENTS.md 第六节定案 #5）。

    两段首尾相接时，第 end-1 帧必须还是前一段、第 end 帧必须已经是后一段 ——
    多一帧少一帧都是 bug，而且屏幕上看不出来，只能逐帧量。
    """

    def test_区间前一帧还是原画面(self, adjacent_broll):
        assert frame_shows(adjacent_broll, BROLL_A[0] - 1, CANVAS, clips.BASE_COLOR)

    def test_首段第一帧就换掉了(self, adjacent_broll):
        assert frame_shows(adjacent_broll, BROLL_A[0], CANVAS, clips.MATERIAL_COLOR)

    def test_首段最后一帧还在(self, adjacent_broll):
        assert frame_shows(adjacent_broll, BROLL_A[1] - 1, CANVAS, clips.MATERIAL_COLOR)

    def test_相邻段第一帧已经是后一段(self, adjacent_broll):
        """首尾相接处不能多一帧前一段：半开区间 [10,20) 不含第 20 帧。"""
        assert frame_shows(adjacent_broll, BROLL_A[1], CANVAS, clips.MATERIAL_COLOR_2)

    def test_后段最后一帧还在(self, adjacent_broll):
        assert frame_shows(adjacent_broll, BROLL_B[1] - 1, CANVAS, clips.MATERIAL_COLOR_2)

    def test_区间后一帧换回原画面(self, adjacent_broll):
        assert frame_shows(adjacent_broll, BROLL_B[1], CANVAS, clips.BASE_COLOR)

    def test_总帧数没被空镜改掉(self, adjacent_broll):
        """覆盖式剪辑的前提：空镜只是换画面，不改总时长（AGENTS.md 定案 #4）。"""
        assert abs(_counted_frames(adjacent_broll) - PAIR_FRAMES) <= 1
