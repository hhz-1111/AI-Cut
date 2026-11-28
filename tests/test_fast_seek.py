"""输入侧 `-ss` 快速定位（T-02.10b）：关时逐字节不变、开时只动 base 一路、失败回退。

分两层：
  · 纯滤镜串（不跑 ffmpeg）：关 flag 的滤镜串快照、开 flag 的 `-ss`/trim/atrim 值；
  · 真渲染（render 标记）：旧 vs 新逐帧 MAE、音视频时长、咔哒起始帧、fps 解耦、整片。

为什么快照写死 sha1：这条改动的硬要求是"关时滤镜串逐字节不变"。断了就说明
有人的改动混进了老路径，比"肉眼看滤镜串差不多"可靠得多。
"""

import hashlib
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from golden import clip_factory as clips
from golden.timeline_fixture import convert, timeline
from server.domain.render.models import (BaseSpec, BgmSpec, BrollSpec, Canvas,
                                         Material, RenderPlan)
from server.domain.timeline.segment import crop_timeline
from server.infra.media import find_ffmpeg, probe
from server.infra.render import fast_seek, render, runner
from server.infra.render.graph import FilterGraph, build_graph

FILES = {"mat": "/fake/ast_broll.mp4", "bgm_001": "/fake/ast_bgm.mp4"}
BASE_PATH = "/fake/ast_base.mp4"
FPS = 30

#: 改动前从 HEAD 取的三份快照（滤镜串 / 命令行）。关 flag 时必须逐字节一致；
#: 红了先确认是不是别人改了 graph.py，是预期改动再重新取快照。
#: 2026-11-28 P0-D：fixture 默认字幕行挪进空镜区间后，middle/decoupled 的裁剪片段
#: 第一次带上字幕滤镜（以前字幕在空镜外、被可见性过滤掉了），按约定重取这两份。
SNAPSHOT = {
    "head": ("e3489c80da1a3c0618ec8992d1cb4488b954f273",
             "4339e5302c7ff7140c3c979c9a9978f5c2494179"),
    "middle": ("ae5dd44ac14f8763183cf459a678314e54ab2063",
               "6d43e0762e4c1f2869d27961b511a63a08420745"),
    "decoupled": ("3d5ccc8c61551842ba279addd471753b125f7d20",
                  "90cf2c7a983e6feeb8c1cd2bd5eb73dfe5ffaf08"),
}
DECOUPLED_BASE = {"asset_id": "ast_base", "in_frame": 630, "out_frame": 1230,
                  "source_fps": "60"}


def _sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _cases() -> dict:
    return {
        "head": crop_timeline(timeline(), 0, 150),
        "middle": crop_timeline(timeline(), 100, 250),
        "decoupled": crop_timeline(timeline(base=DECOUPLED_BASE), 100, 250),
    }


def _plan_and_paths(case_timeline, tmp_path):
    planned = convert(case_timeline, tmp_path)
    paths = dict(planned.asset_paths)
    paths.update(FILES)
    return planned.plan, paths


def _graph_of(case_timeline, tmp_path, seek=fast_seek.AUTO):
    plan, paths = _plan_and_paths(case_timeline, tmp_path)
    return build_graph(plan, BASE_PATH, paths, seek=seek)


def _seeked_inputs(args: list[str]) -> list[str]:
    """命令里"前面紧贴 -ss 的 -i"各自是哪个输入文件（应该只有 base 一个）。"""
    return [args[index + 1] for index, value in enumerate(args)
            if value == "-i" and index >= 2 and args[index - 2] == "-ss"]


class Test关时逐字节不变:
    @pytest.mark.parametrize("name", list(SNAPSHOT))
    def test_滤镜串和命令行等于HEAD快照(self, name, tmp_path, monkeypatch):
        # 默认已转正（开），要验"关时不变"必须显式关
        monkeypatch.setenv(fast_seek.FLAG_ENV, "0")
        graph = _graph_of(_cases()[name], tmp_path / name)

        assert _sha1(graph.filter_complex) == SNAPSHOT[name][0]
        assert _sha1("\n".join(graph.command_args())) == SNAPSHOT[name][1]
        assert (graph.seek_sec, graph.seek_input, graph.fallback) == (0.0, None, None)

    def test_显式关和开关关结果一样(self, tmp_path):
        """seek=None（强制老路）和 AUTO+env 关必须是同一张图。"""
        case = _cases()["middle"]
        forced_off = _graph_of(case, tmp_path / "a", seek=None)
        auto_off = _graph_of(case, tmp_path / "b", seek=None)

        assert forced_off.filter_complex == auto_off.filter_complex
        assert forced_off.command_args() == auto_off.command_args()


class Test开时只动base:
    def test_ss紧贴base其它输入没有(self, tmp_path, monkeypatch):
        monkeypatch.setenv(fast_seek.FLAG_ENV, "1")
        graph = _graph_of(_cases()["middle"], tmp_path)
        args = graph.command_args()

        assert _seeked_inputs(args) == [BASE_PATH]
        assert args.count("-ss") == 1
        assert args[args.index("-ss") + 1] == "24.333333"

    def test_视频链只截保留帧数不再裁起点(self, tmp_path, monkeypatch):
        monkeypatch.setenv(fast_seek.FLAG_ENV, "1")
        graph = _graph_of(_cases()["middle"], tmp_path)
        base_chain = next(part for part in graph.filter_complex.split(";")
                          if part.strip().startswith("[0:v]"))

        assert "trim=start_frame" not in base_chain
        assert base_chain.strip().startswith("[0:v]trim=end_frame=150,"
                                             "setpts=PTS-STARTPTS")

    def test_原声不再二次裁剪(self, tmp_path, monkeypatch):
        """输入已经跳过了段起点，atrim 再按老起点裁一次就会少一截。"""
        monkeypatch.setenv(fast_seek.FLAG_ENV, "1")
        graph = _graph_of(_cases()["middle"], tmp_path)

        assert "[0:a]atrim=duration=5," in graph.filter_complex
        assert "atrim=start=24.3333" not in graph.filter_complex

    def test_fps解耦按源帧换算(self, tmp_path, monkeypatch):
        """源 60fps / 工程 30fps：seek 用源帧秒数，保留帧数也是源帧数。"""
        monkeypatch.setenv(fast_seek.FLAG_ENV, "1")
        graph = _graph_of(_cases()["decoupled"], tmp_path)
        args = graph.command_args()

        assert args[args.index("-ss") + 1] == "24.333333"
        assert "[0:v]trim=end_frame=300," in graph.filter_complex
        assert "fps=30" in graph.filter_complex

    def test_残差起点会补裁(self, tmp_path):
        """源 24fps/工程 30fps、起点 3 帧：seek 点比旧音频起点早 16.7ms，要补裁。"""
        plan = _plan(start_frame=3, count=100, source_fps=24.0)
        graph = build_graph(plan, "base.mp4", {}, seek=fast_seek.plan_for(
            plan, env={fast_seek.FLAG_ENV: "1"}))

        assert "atrim=start=0.016667" in graph.filter_complex

    def test_回退图就是关flag时那张图(self, tmp_path, monkeypatch):
        monkeypatch.setenv(fast_seek.FLAG_ENV, "1")
        case = _cases()["middle"]
        fast_graph = _graph_of(case, tmp_path / "fast")
        legacy = _graph_of(case, tmp_path / "legacy", seek=None)

        assert fast_graph.fallback is not None
        assert fast_graph.fallback.filter_complex == legacy.filter_complex
        assert fast_graph.fallback.command_args() == legacy.command_args()
        assert "-ss" not in fast_graph.fallback.command_args()


class Test开关与条件:
    @pytest.mark.parametrize("value, expected", [
        ("1", True), ("true", True), ("on", True), ("YES", True),
        ("0", False), ("", True), ("off", False), ("false", False),
        ("no", False), ("garbage", True)])
    def test_开关解析(self, value, expected):
        assert fast_seek.enabled({fast_seek.FLAG_ENV: value}) is expected

    def test_默认不设就是开(self, tmp_path, monkeypatch):
        monkeypatch.delenv(fast_seek.FLAG_ENV, raising=False)
        graph = _graph_of(_cases()["middle"], tmp_path)
        assert "-ss" in graph.command_args()

    def test_段起点0不启用(self):
        plan = _plan(start_frame=0, count=150)
        assert fast_seek.plan_for(plan, env={fast_seek.FLAG_ENV: "1"}) is None

    def test_开关关不启用(self):
        plan = _plan(start_frame=630, count=150)
        assert fast_seek.plan_for(plan, env={fast_seek.FLAG_ENV: "0"}) is None

    def test_启用时数字对得上(self):
        seek = fast_seek.plan_for(_plan(start_frame=630, count=150),
                                  env={fast_seek.FLAG_ENV: "1"})

        assert (seek.start_src_frame, seek.count_src_frames) == (630, 150)
        assert seek.offset_sec == 21.0
        assert seek.audio_skip_sec == 0.0


class Test失败回退:
    def test_快进失败自动用旧图重跑(self, tmp_path, monkeypatch):
        fallback = FilterGraph(filter_complex="", video_label="v", audio_label=None,
                               inputs=["a.mp4"])
        fast = FilterGraph(filter_complex="", video_label="v", audio_label=None,
                           inputs=["a.mp4"], seek_sec=1.0, seek_input=0,
                           fallback=fallback)
        calls = []

        def fake_run(graph, target, total_frames, fps, on_progress, encoder, timeout, output_fps=None):
            calls.append(graph)
            if len(calls) == 1:
                raise runner.RenderFailed("模拟快进失败")
            return runner.RenderResult(output=Path(target), elapsed_sec=0.1)

        monkeypatch.setattr(runner, "_run_graph", fake_run)
        result = runner.render(fast, tmp_path / "out.mp4", total_frames=10,
                               fps=30.0, encoder="libx264")

        assert calls == [fast, fallback]
        assert "回退" in result.tail_log

    def test_没有回退图就直接抛(self, tmp_path, monkeypatch):
        graph = FilterGraph(filter_complex="", video_label="v", audio_label=None,
                            inputs=["a.mp4"])

        def fake_run(graph, target, total_frames, fps, on_progress, encoder, timeout, output_fps=None):
            raise runner.RenderFailed("模拟失败")

        monkeypatch.setattr(runner, "_run_graph", fake_run)
        with pytest.raises(runner.RenderFailed):
            runner.render(graph, tmp_path / "out.mp4", total_frames=10,
                          fps=30.0, encoder="libx264")


# ---------- 真渲染 ----------

def _plan(start_frame: int, count: int, source_fps: float = 0.0,
          brolls=(), bgms=(), materials=None) -> RenderPlan:
    return RenderPlan(
        canvas=Canvas(width=360, height=640), fps=Fraction(FPS, 1),
        base=BaseSpec(source_index=0, width=360, height=640, frame_count=count,
                      start_frame=start_frame, has_audio=True,
                      source_fps=source_fps),
        materials=dict(materials or {}), brolls=list(brolls), bgms=list(bgms))


def _make_click_clip(target: Path, frames: int, fps: int, encoder) -> Path:
    """造一条带"每 0.5 秒一声咔哒"的源片，用来量音画是否同步。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    length = frames / fps
    volume = "volume=volume='if(lt(mod(t,0.5),0.01),1,0)':eval=frame"
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi", "-i",
               f"testsrc=size=360x640:rate={fps}:duration={length}",
               "-f", "lavfi", "-i",
               f"sine=frequency=1000:sample_rate=48000:duration={length}",
               "-filter_complex", f"[1:a]{volume}[a]", "-map", "0:v", "-map", "[a]"]
    command += encoder.args + ["-g", "15", "-c:a", "aac", "-b:a", "192k",
                               "-ar", "48000", str(target)]
    subprocess.run(command, capture_output=True, check=True)
    return target


def _render_pair(plan, base, files, folder, encoder, total_frames=None):
    """同一张施工单渲两遍：旧路径 vs 快进路径。"""
    folder.mkdir(parents=True, exist_ok=True)
    total = total_frames or plan.base.frame_count
    seek = fast_seek.plan_for(plan, env={fast_seek.FLAG_ENV: "1"})
    assert seek is not None, "这个用例应该启用快进"
    old = render(build_graph(plan, str(base), files, seek=None),
                 folder / "old.mp4", total_frames=total, fps=float(plan.fps),
                 encoder=encoder.name).output
    new = render(build_graph(plan, str(base), files, seek=seek),
                 folder / "new.mp4", total_frames=total, fps=float(plan.fps),
                 encoder=encoder.name).output
    return old, new


def _decoded(path: Path) -> np.ndarray:
    raw = subprocess.run([str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
                          "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 640, 360, 3).astype(np.float32)


def _frame_mae(left: np.ndarray, right: np.ndarray) -> float:
    count = min(len(left), len(right))
    return float(np.abs(left[:count] - right[:count]).mean())


def _durations(path: Path) -> dict:
    info = probe(path)
    return {"video": info.video.duration_sec,
            "audio": info.audio.duration_sec if info.audio else 0.0,
            "container": info.container.duration_sec}


def _click_frames(path: Path) -> list[int]:
    """把成片音轨按 30fps 切帧，返回"咔哒起始帧"。旧/新必须完全一样。"""
    raw = subprocess.run([str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
                          "-i", str(path), "-vn", "-f", "s16le", "-ac", "1",
                          "-ar", "8000", "-"], capture_output=True,
                         check=True).stdout
    data = np.frombuffer(raw, np.int16).astype(np.float32)
    per = 8000 // FPS
    count = len(data) // per
    energy = np.abs(data[:count * per]).reshape(count, per).max(axis=1)
    loud = energy > energy.max() * 0.3
    return [index for index in range(count)
            if loud[index] and (index == 0 or not loud[index - 1])]


@pytest.fixture(scope="module")
def base(tmp_path_factory, encoder):
    return _make_click_clip(tmp_path_factory.mktemp("seek") / "base30.mp4",
                            400, 30, encoder)


@pytest.fixture(scope="module")
def base60(tmp_path_factory, encoder):
    return _make_click_clip(tmp_path_factory.mktemp("seek60") / "base60.mp4",
                            800, 60, encoder)


@pytest.mark.render
class Test真渲染:
    def test_段渲染旧新逐帧一致(self, base, tmp_path, encoder):
        plan = _plan(start_frame=108, count=150)
        old, new = _render_pair(plan, base, {}, tmp_path / "seg", encoder)

        left, right = _decoded(old), _decoded(new)
        assert len(left) == len(right) == 150
        assert _frame_mae(left, right) <= 1.0
        old_facts, new_facts = _durations(old), _durations(new)
        for key in ("video", "audio", "container"):
            assert abs(old_facts[key] - new_facts[key]) <= 1 / FPS + 0.01
        assert abs(old_facts["video"] - 5.0) <= 1 / FPS + 0.01
        assert _click_frames(old) == _click_frames(new)

    def test_带空镜和BGM的段也一致(self, base, tmp_path, encoder):
        material = Material(id="mat", source_index=1, available_frames=400,
                            width=360, height=640, fps=30.0)
        plan = _plan(
            start_frame=108, count=150, materials={"mat": material},
            brolls=[BrollSpec(id="br", material_id="mat", start_frame=20,
                              end_frame=60)],
            bgms=[BgmSpec(id="bgm", source_index=2, start_frame=0,
                          end_frame=150)])
        files = {"mat": str(clips.make_solid(tmp_path / "mat.mp4", "00CCFF", 400,
                                             encoder)),
                 "bgm": str(clips.make_bgm(tmp_path / "bgm.mp4", 400, encoder))}
        old, new = _render_pair(plan, base, files, tmp_path / "mix", encoder)

        left, right = _decoded(old), _decoded(new)
        assert len(left) == len(right) == 150
        assert _frame_mae(left, right) <= 1.0
        assert _click_frames(old) == _click_frames(new)

    def test_fps解耦段也一致(self, base60, tmp_path, encoder):
        """源 60fps / 工程 30fps：seek 和 trim 都用源帧换算，输出仍是 30fps。"""
        plan = _plan(start_frame=216, count=60, source_fps=60.0)
        old, new = _render_pair(plan, base60, {}, tmp_path / "dec", encoder)

        left, right = _decoded(old), _decoded(new)
        assert len(left) == len(right) == 60
        assert _frame_mae(left, right) <= 1.0
        assert _click_frames(old) == _click_frames(new)

    def test_整片渲染_in_frame非0也一致(self, base, tmp_path, encoder):
        """整片（不是段）在 in_frame>0 时也走同一条快进路：逐帧必须一致。"""
        plan = _plan(start_frame=108, count=292)
        old, new = _render_pair(plan, base, {}, tmp_path / "whole", encoder,
                                total_frames=292)

        left, right = _decoded(old), _decoded(new)
        assert len(left) == len(right) == 292
        assert _frame_mae(left, right) <= 1.0
