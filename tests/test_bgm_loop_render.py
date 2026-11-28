"""真渲染：短 BGM 循环之后，片尾仍然有音乐（不是只在第一段响一下就没了）。

护栏用**频段隔离**：源片人声是 440Hz，BGM 是 880Hz；量片尾音量前先 highpass=700，
人声被滤掉，剩下的能量只可能来自 BGM。不循环时片尾是纯人声，滤完几乎是静音。

要 ffmpeg 真渲染。测试机器上 nvenc 经常跑不起来，这里固定用 libx264 ——
循环行为和编码器无关。想跑快点：pytest -m "not render"
"""

import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from golden import clip_factory as clips
from server.domain.render.assets import MediaDetails
from server.domain.render.models import BaseSpec, Canvas, RenderPlan
from server.domain.render.plan_bgm import bgm_specs
from server.domain.timeline.models import Timeline
from server.infra.media import find_ffmpeg, probe
from server.infra.render import build_graph, render

pytestmark = pytest.mark.render

FPS = Fraction(30, 1)
CANVAS = (360, 640)
#: 成片 5 秒；BGM 素材只有 1 秒，不循环的话第 1 秒之后就没声了。
OUT_FRAMES = 150
BGM_FRAMES = 30

#: 人声和 BGM 的频率要拉开：highpass=1000 两级串联能把 300Hz 人声压掉 40dB 以上，
#: 剩下测到的能量只可能来自 2000Hz 的 BGM。
VOICE_HZ = 300
BGM_HZ = 2000


class _SoftwareEncoder:
    """固定软编。conftest 的 encoder 夹具可能选到跑不动的 nvenc，这条用例不赌显卡。"""

    name = "libx264"
    args = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
            "-pix_fmt", "yuv420p"]


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("bgm_loop")
    encoder = _SoftwareEncoder()
    return {
        "base": clips.make_base(folder / "base.mp4", OUT_FRAMES, encoder, tone_hz=VOICE_HZ),
        "bgm": clips.make_solid(folder / "bgm.mp4", "000000", BGM_FRAMES, encoder,
                                tone_hz=BGM_HZ),
    }


def _plan(loop: bool) -> RenderPlan:
    timeline = Timeline.from_dict({
        "project_id": "prj_test", "fps": "30", "duration_frames": OUT_FRAMES,
        "audio_tracks": [{"id": "bgm_1", "kind": "bgm", "asset_id": "ast_bgm",
                          "start_frame": 0, "end_frame": OUT_FRAMES,
                          "loop": loop, "gain_db": 0.0}],
    })
    details = MediaDetails(width=0, height=0, frame_count=BGM_FRAMES,
                           has_audio=True, has_video=False, fps="30")
    bgms = bgm_specs(timeline, lambda asset_id: 1, lambda asset_id: details)
    return RenderPlan(
        canvas=Canvas(width=CANVAS[0], height=CANVAS[1]),
        fps=FPS,
        base=BaseSpec(source_index=0, width=CANVAS[0], height=CANVAS[1],
                      frame_count=OUT_FRAMES, start_frame=0, has_audio=True),
        bgms=bgms,
    )


def _render(sources, folder: Path, loop: bool) -> Path:
    graph = build_graph(_plan(loop), str(sources["base"]), {"bgm_1": str(sources["bgm"])})
    return render(graph, folder / f"{'loop' if loop else 'once'}.mp4",
                  total_frames=OUT_FRAMES, fps=float(FPS),
                  encoder=_SoftwareEncoder.name).output


@pytest.fixture(scope="module")
def outputs(sources, tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("bgm_out")
    return {"loop": _render(sources, folder, True), "once": _render(sources, folder, False)}


def _bgm_band_db(path: Path, start_sec: float, length_sec: float) -> float:
    """只量 1000Hz 以上（BGM 在 2000Hz），返回那一段的平均音量 dB。

    两级 highpass 串联：一阶拐点太缓，人声会漏过来十几个 dB，分不出有没有 BGM。
    """
    command = [str(find_ffmpeg()), "-hide_banner", "-nostats",
               "-ss", f"{start_sec}", "-t", f"{length_sec}", "-i", str(path),
               "-map", "0:a", "-af", "highpass=f=1000,highpass=f=1000,volumedetect",
               "-f", "null", "-"]
    result = subprocess.run(command, capture_output=True, check=True)
    text = result.stderr.decode("utf-8", errors="replace")
    for line in text.splitlines():
        if "mean_volume" in line:
            return float(line.rsplit("mean_volume:", 1)[1].split("dB")[0])
    raise AssertionError(f"volumedetect 没给 mean_volume：{text[-500:]}")


class TestBgmLoopRender:
    """循环不生效时，片尾会掉成静音 —— 这是唯一能从成片听出来的差别。"""

    def test_循环后片尾还有音乐(self, outputs):
        loop_db = _bgm_band_db(outputs["loop"], 3.5, 1.0)
        once_db = _bgm_band_db(outputs["once"], 3.5, 1.0)

        assert loop_db > once_db + 10, (
            f"循环版片尾 {loop_db:.1f}dB、不循环 {once_db:.1f}dB —— "
            f"差不到 10dB，说明循环没生效（片尾应该只剩人声）")

    def test_总时长仍是时间轴长度(self, outputs):
        """循环只是补 BGM，不许改变总时长（AGENTS.md 定案 #4：覆盖式）。"""
        info = probe(outputs["loop"])

        expected = OUT_FRAMES / float(FPS)
        assert abs(info.container.duration_sec - expected) <= 1 / float(FPS) + 0.03
