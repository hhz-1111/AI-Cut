"""黄金用例：造小素材 → 真渲染 → 量像素和响度。

盯的是这个项目的技术底线（AGENTS.md 第七节）和八个已经踩过的坑
（docs/ENV_VERIFIED.md 第三节）—— 那些坑的共同点是：画面"看起来正常"，
只有量像素才发现错了。所以这里的断言全是量出来的。

跑法：
    .venv\\Scripts\\python.exe -m pytest tests/test_render_golden.py
临时跳过慢用例：
    .venv\\Scripts\\python.exe -m pytest -m "not render"
"""

import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from golden import clip_factory as clips
from golden.pixel import (
    frame_shows,
    mean_volume_db,
    subtitle_pixel,
    subtitle_rows,
)
from server.domain.render.plan_from_timeline import plan_from_timeline
from server.domain.subtitle import SubtitleLine, SubtitleStyle, build
from server.domain.timeline import Timeline
from server.infra.media import FFprobeMediaProbe, LocalLibrary, find_ffprobe
from server.infra.render import (
    AssSpec,
    BaseSpec,
    BgmSpec,
    BrollSpec,
    Canvas,
    Material,
    RenderPlan,
    RenderResult,
    build_graph,
    render,
)

FPS = Fraction(30, 1)
CANVAS = (360, 640)
# 源片 5 秒、成片从第 3.6 秒起（照抄模式 A 的形态：源片前面那段不要）
SKIP_FRAMES = 108
BASE_FRAMES = 150
OUT_FRAMES = BASE_FRAMES - SKIP_FRAMES
BROLL = (10, 20)  # 半开区间 [10, 20)

pytestmark = pytest.mark.render


def _plan(plan_base, materials, brolls, **extra) -> RenderPlan:
    return RenderPlan(
        canvas=Canvas(width=CANVAS[0], height=CANVAS[1]),
        fps=FPS,
        base=plan_base,
        materials=materials,
        brolls=brolls,
        **extra,
    )


@pytest.fixture(scope="module")
def tones(tmp_path_factory, encoder) -> tuple[Path, Path]:
    """源片（440Hz 人声）和 BGM（880Hz）。

    两个文件必须分两条命令造：-shortest 是全局参数，一条命令出两个输出时
    会把两个输出一起砍到最短的那个长度，BGM 会被裁成空轨。
    """
    folder = tmp_path_factory.mktemp("tones")
    voice = clips.make_base(folder / "voice.mp4", BASE_FRAMES, encoder)
    bgm = clips.make_bgm(folder / "bgm.mp4", BASE_FRAMES, encoder)
    return voice, bgm


@pytest.fixture(scope="module")
def gold(tmp_path_factory, encoder) -> dict:
    """一条源片 + 一段空镜素材，够下面所有像素用例共用。"""
    folder = tmp_path_factory.mktemp("gold")
    base = clips.make_base(folder / "base.mp4", BASE_FRAMES, encoder)
    material = clips.make_material(folder / "material.mp4", 90, encoder)
    return {"base": base, "material": material, "dir": folder}


def _subtitle_ass(folder: Path) -> Path:
    # y 按基准画布写死：0.7 × 1920 = 1344，换算到 360×640 就是第 448 行
    style = SubtitleStyle(font="Arial", size=40, primary_color=clips.SUB_COLOR,
                          outline_width=0, shadow_depth=0, bold=True, y=1344)
    lines = [SubtitleLine(start_frame=0, end_frame=OUT_FRAMES, text="████████")]

    target = folder / "golden.ass"
    build(lines, style, CANVAS, FPS).save(target)
    return target


def _base_spec(source_index: int = 0, has_audio: bool = True) -> BaseSpec:
    return BaseSpec(source_index=source_index, width=CANVAS[0], height=CANVAS[1],
                    frame_count=OUT_FRAMES, start_frame=SKIP_FRAMES, has_audio=has_audio)


def _material_of(gold: dict, source_index: int = 1, mid: str = "mat") -> Material:
    return Material(id=mid, source_index=source_index, available_frames=90,
                    width=CANVAS[0], height=CANVAS[1])


def _one_broll(mid: str = "mat", **extra) -> BrollSpec:
    return BrollSpec(id="br_1", material_id=mid, start_frame=BROLL[0], end_frame=BROLL[1], **extra)


def _draw(files: dict, plan: RenderPlan, out: Path, encoder) -> RenderResult:
    """files 是 {素材 id: 文件路径}，另外必须有 "base" 指定源片。"""
    graph = build_graph(plan, str(files["base"]), files)
    return render(graph, out, total_frames=plan.base.frame_count,
                  fps=float(FPS), encoder=encoder.name)


def _probe_frames(path: Path) -> int:
    """成片真实帧数取的是视频流，不是容器时长 —— 音频尾部填充会把时长拖长。"""
    command = [str(find_ffprobe()), "-v", "error", "-select_streams", "v:0",
               "-count_frames", "-show_entries", "stream=nb_read_frames",
               "-of", "csv=p=0", str(path)]
    result = subprocess.run(command, capture_output=True, check=True)
    return int(result.stdout.decode().strip())


def _probe_audio_streams(path: Path) -> int:
    command = [str(find_ffprobe()), "-v", "error", "-select_streams", "a",
               "-show_entries", "stream=index", "-of", "csv=p=0", str(path)]
    return len([line for line in subprocess.run(command, capture_output=True, check=True)
                .stdout.decode().splitlines() if line.strip()])


@pytest.fixture(scope="module")
def rendered(tmp_path_factory, encoder, gold) -> Path:
    """带空镜和字幕的成片。像素用例共用一份，不用每条都重渲染一遍。"""
    material = _material_of(gold)
    plan = _plan(_base_spec(), {"mat": material}, [_one_broll()],
                 subtitles=AssSpec.of(_subtitle_ass(gold["dir"])))
    files = {"base": gold["base"], "mat": gold["material"]}
    return _draw(files, plan, tmp_path_factory.mktemp("rendered") / "rendered.mp4",
                 encoder).output


class TestGoldBroll:
    """空镜落点：区间外必须是原画面，区间内必须是空镜。差一帧就是 bug。"""

    def test_空镜前一帧还是原画面(self, rendered):
        assert _looks_like(rendered, BROLL[0] - 1, clips.BASE_COLOR)

    def test_空镜第一帧就换掉了(self, rendered):
        assert _looks_like(rendered, BROLL[0], clips.MATERIAL_COLOR)

    def test_空镜最后一帧还在(self, rendered):
        assert _looks_like(rendered, BROLL[1] - 1, clips.MATERIAL_COLOR)

    def test_空镜后一帧换回来(self, rendered):
        assert _looks_like(rendered, BROLL[1], clips.BASE_COLOR)

    def test_成片帧数精确(self, rendered):
        """多一帧少一帧都是 bug —— 覆盖式剪辑的前提就是总时长不变。"""
        assert _probe_frames(rendered) == OUT_FRAMES

    def test_成片音轨还在(self, rendered):
        assert _probe_audio_streams(rendered) == 1


@pytest.fixture(scope="module")
def played(tmp_path_factory, encoder) -> Path:
    """空镜 [40, 90)，素材是"前 30 帧青、后 30 帧橙"。

    区间起点（第 40 帧）故意远离 0：素材链要是没被推到空镜起点，
    overlay 到第 40 帧时早就把素材消费完了，只能重复最后一帧 —— 整段全橙。
    """
    folder = tmp_path_factory.mktemp("played")
    base = clips.make_base(folder / "base.mp4", 100, encoder, tone_hz=0)
    material_path = clips.make_two_tone(folder / "two.mp4", 30, encoder)
    material = Material(id="mat", source_index=1, available_frames=60,
                        width=CANVAS[0], height=CANVAS[1])
    spec = BaseSpec(source_index=0, width=CANVAS[0], height=CANVAS[1],
                    frame_count=100, start_frame=0, has_audio=False)
    broll = BrollSpec(id="br_1", material_id="mat", start_frame=40, end_frame=90)
    return _draw({"base": base, "mat": material_path},
                 _plan(spec, {"mat": material}, [broll]),
                 folder / "played.mp4", encoder).output


class TestGoldBrollPlayback:
    """空镜素材必须真的在放。曾经整段定格在素材最后一帧，屏幕上完全看不出来。"""

    def test_第一帧是素材的开头(self, played):
        assert _looks_like(played, 40, clips.MATERIAL_COLOR)

    def test_画面沿着素材往后走(self, played):
        assert _looks_like(played, 69, clips.MATERIAL_COLOR)
        assert _looks_like(played, 70, clips.MATERIAL_COLOR_2)

    def test_区间外还是原画面(self, played):
        assert _looks_like(played, 39, clips.BASE_COLOR)
        assert _looks_like(played, 90, clips.BASE_COLOR)

    def test_成片没被砍短(self, played):
        assert _probe_frames(played) == 100


class TestGoldOverlap:
    """字幕必须盖在空镜之上。顺序写反的话，屏幕上看不出，量像素才发现。"""

    def test_空镜区间内字幕还看得见(self, rendered):
        rows = _subtitle_rows(rendered, BROLL[0] + 5)
        assert rows, "空镜区间里找不到字幕 —— 字幕被空镜盖住了，滤镜顺序反了"

    def test_字幕中心落在指定高度(self, rendered):
        rows = _subtitle_rows(rendered, BROLL[0] + 5)
        center = (rows[0] + rows[-1]) / 2
        assert abs(center - CANVAS[1] * 0.7) < 20

    def test_字幕颜色没被写反(self, rendered):
        """ASS 是 &HAABBGGRR 不是 RGB。当成 RGB 写的话红蓝互换，而且不报错。

        品红 (#FF00FF) 的红蓝相等、绿最低；一旦红蓝互换就变成绿色——正好被这条抓住。
        """
        pixel = subtitle_pixel(rendered, BROLL[0] + 5, CANVAS, clips.SUB_COLOR)
        red, green, blue = pixel

        assert green < red / 2 and green < blue / 2, f"字幕颜色不对，量到的是 {pixel}"


class TestGoldAudio:
    def _bgm_plan(self, gold, **spec) -> RenderPlan:
        settings = {"id": "bgm", "source_index": 2, "start_frame": 0, "end_frame": OUT_FRAMES}
        settings.update(spec)
        return _plan(_base_spec(), {"mat": _material_of(gold)}, [_one_broll()],
                     bgms=[BgmSpec(**settings)])

    def _bgm_files(self, tones, gold) -> dict:
        voice, bgm = tones
        return {"base": voice, "mat": gold["material"], "bgm": bgm}

    def test_bgm_能混进去不崩(self, tones, gold, tmp_path, encoder):
        """不开闪避的 BGM 也必须能出片。

        原来只要计划里有 BGM 就给原声加了 asplit，却没给 [duck_src] 接收方，
        ffmpeg 直接报 "output 1 unconnected" 罢工 —— 这条以前从没跑过。
        """
        output = _draw(self._bgm_files(tones, gold), self._bgm_plan(gold),
                       tmp_path / "bgm.mp4", encoder).output

        assert _probe_audio_streams(output) == 1
        assert _probe_frames(output) == OUT_FRAMES

    def test_bgm_让整条音轨更响(self, tones, gold, tmp_path, encoder):
        """坑：amix 少了 normalize=0 音量会被莫名其妙压低 —— 混完反而更小就是它。"""
        output = _draw(self._bgm_files(tones, gold), self._bgm_plan(gold),
                       tmp_path / "bgm.mp4", encoder).output
        voice_path, _ = tones

        assert mean_volume_db(output) > mean_volume_db(voice_path) + 3.0

    def test_开了闪避也能出片(self, tones, gold, tmp_path, encoder):
        """sidechaincompress 这条路以前也从没跑过。"""
        plan = self._bgm_plan(gold, ducking=True)
        output = _draw(self._bgm_files(tones, gold), plan,
                       tmp_path / "ducked.mp4", encoder).output

        assert _probe_audio_streams(output) == 1

    def test_无声源片也能出片(self, tmp_path, encoder):
        """没有音轨的分支以前从没跑过。它不该崩，也不该凭空造出音轨。"""
        base = clips.make_base(tmp_path / "silent.mp4", BASE_FRAMES, encoder, tone_hz=0)
        plan = _plan(_base_spec(has_audio=False), {}, [])
        output = _draw({"base": base}, plan, tmp_path / "silent_out.mp4", encoder).output

        assert _probe_audio_streams(output) == 0
        assert _probe_frames(output) == OUT_FRAMES


@pytest.fixture(scope="module")
def converted(tmp_path_factory, encoder) -> Path:
    """真素材 → 工程 JSON → plan_from_timeline（真库/真 ffprobe）→ 渲染。

    别的像素用例都是手拼施工单；这条补的是"时间轴 JSON 直接进转换器"那条路
    （api_render 走 HTTP，覆盖不到转换器本身）。原 tests/test_convert_e2e.py
    里唯一有独立价值的一条并到这里。
    """
    folder = tmp_path_factory.mktemp("converted")
    library = folder / "library"
    clips.make_base(library / "ast_base_001.mp4", SKIP_FRAMES + OUT_FRAMES, encoder)
    clips.make_material(library / "ast_broll_778.mp4", 90, encoder)
    project = {
        "schema_version": "2.0",
        "project_id": "prj_converted",
        "fps": "30",
        "duration_frames": OUT_FRAMES,
        "canvas": {"w": CANVAS[0], "h": CANVAS[1], "bg": "#000000"},
        "base": {"asset_id": "ast_base_001", "in_frame": SKIP_FRAMES,
                 "out_frame": SKIP_FRAMES + OUT_FRAMES},
        "brolls": [{
            "id": "br_001", "start_frame": BROLL[0], "end_frame": BROLL[1],
            "asset": {"asset_id": "ast_broll_778"}, "fit": {"mode": "cover_crop"},
        }],
        "subtitles": {"enabled": False, "lines": []},
        "audio_tracks": [],
    }
    library_scan = LocalLibrary.scan(library)
    planned = plan_from_timeline(Timeline.from_dict(project), library_scan,
                                 FFprobeMediaProbe(), folder / "work")
    graph = build_graph(planned.plan, library_scan.path_of("ast_base_001"),
                        planned.asset_paths)

    return render(graph, folder / "converted.mp4",
                  total_frames=planned.plan.base.frame_count,
                  fps=float(planned.plan.fps), encoder=encoder.name).output


class TestConvertedTimeline:
    """时间轴 JSON 直接进转换器（真库 + 真 ffprobe）再出片的那条路。"""

    def test_转换器真探测链路_空镜第一帧就换掉(self, converted):
        assert _looks_like(converted, BROLL[0], clips.MATERIAL_COLOR)
        assert _probe_frames(converted) == OUT_FRAMES


def _looks_like(output: Path, frame_index: int, color: str) -> bool:
    """成片这一帧的主色调，是不是给定的颜色。"""
    return frame_shows(output, frame_index, CANVAS, color)


def _subtitle_rows(output: Path, frame_index: int) -> list[int]:
    """这一帧里哪些行有字幕色。空列表就说明字幕没烧上去。"""
    return subtitle_rows(output, frame_index, CANVAS, clips.SUB_COLOR)

