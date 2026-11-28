"""导出帧率（2026-11-14 用户决定：导出可选 25/30/60，默认工程帧率）。

这里都是**不跑 ffmpeg** 的单元测试：
  · 帧率换算/写法（含 29.97 的 Fraction）；
  · 成片指纹/设置里必须带帧率（不然 30 改 60 会复用旧片）；
  · runner 命令行加 `-r <fps> -fps_mode cfr`（只动输出端）；
  · service 按成片帧率上报帧数、`RenderResult.fps`；
  · BGM 素材是 29.97（探测给 "30000/1001"）时不再 `float()` 崩。
真跑 ffmpeg 的验收在 `tests/test_apply_source_fps.py`（render 标记）。
"""

from fractions import Fraction

import pytest

from golden.timeline_fixture import DETAILS, FakeProbe, make_resolver, timeline
from server.api.export_support import (
    ExportSetupError,
    export_fps_of,
    prepare,
    render_key,
    settings_dict,
)
from server.domain.render.assets import MediaDetails
from server.domain.render.plan_bgm import _material_frames
from server.domain.render.service import (
    RenderOutcome,
    fps_of_text,
    fps_text,
    output_frame_count,
    render_project,
)
from server.domain.timeline import Timeline
from server.infra.render.graph import FilterGraph
from server.infra.render.runner import _build_command


def _timeline(fps: str = "30") -> Timeline:
    return Timeline.from_dict({
        "schema_version": "2.0", "project_id": "x", "fps": fps,
        "duration_frames": 0, "canvas": {}, "base": {}, "brolls": [],
        "subtitles": {"enabled": False, "lines": []}, "audio_tracks": []})


class TestFpsText:
    def test_整数帧率写成整数(self):
        assert fps_text(Fraction(25)) == "25"
        assert fps_text(Fraction(60)) == "60"

    def test_ntsc帧率写成分数(self):
        assert fps_text(Fraction(30000, 1001)) == "30000/1001"
        assert fps_text(Fraction(60000, 1001)) == "60000/1001"

    def test_空值返回_none(self):
        assert fps_of_text("") is None
        assert fps_of_text(None) is None
        assert fps_of_text("60") == Fraction(60)
        assert fps_of_text("30000/1001") == Fraction(30000, 1001)


class TestOutputFrameCount:
    def test_同帧率帧数不变(self):
        assert output_frame_count(900, Fraction(30), Fraction(30)) == 900

    def test_换60fps帧数翻倍(self):
        assert output_frame_count(900, Fraction(30), Fraction(60)) == 1800

    def test_换25fps帧数变少(self):
        assert output_frame_count(900, Fraction(30), Fraction(25)) == 750

    def test_没选帧率按工程帧数(self):
        assert output_frame_count(900, Fraction(30), None) == 900

    def test_29点97按分数换(self):
        """900 帧 @30 → 60fps 是 1800；@30000/1001 时 round 到整数帧。"""
        assert output_frame_count(900, Fraction(30), Fraction(60000, 1001)) == 1798


class TestExportFpsOf:
    def test_没给就用工程帧率(self):
        assert export_fps_of(_timeline("25"), None) == Fraction(25)
        assert export_fps_of(_timeline("25"), "  ") == Fraction(25)

    def test_认固定档位和分数(self):
        tl = _timeline("25")
        assert export_fps_of(tl, "60") == Fraction(60)
        assert export_fps_of(tl, "30000/1001") == Fraction(30000, 1001)
        assert export_fps_of(tl, "29.97") == Fraction(30000, 1001)

    def test_看不懂给人话_422文案(self):
        with pytest.raises(ExportSetupError) as err:
            export_fps_of(_timeline("25"), "很快")
        assert "帧率看不懂" in str(err.value)

    def test_零或负数拦住(self):
        with pytest.raises(ExportSetupError):
            export_fps_of(_timeline("25"), "0")


class TestFpsInRenderKey:
    def test_换帧率指纹就变(self):
        assert render_key(True, "tencent", "30") != render_key(True, "tencent", "60")

    def test_换logo样式指纹就变(self):
        from server.api.export_support import overlay_ids
        assert render_key(True, "", "30", "logo") != render_key(
            True, "", "30", "logo_banner_red")
        assert overlay_ids(True, "", "logo_banner_red") == ["logo_banner_red"]
        assert overlay_ids(False, "", "logo_banner_red") == []

    def test_帧率不变指纹不变(self):
        assert render_key(False, "", "30") == render_key(False, "", "30")

    def test_旧调用不传帧率也有值(self):
        assert "fps=" in render_key(False, "")

    def test_设置里记帧率(self):
        data = settings_dict("a", "b", True, "tencent", (720, 1280), "60")
        assert data["fps"] == "60"


class TestPrepare:
    def test_角标预检带上帧率(self):
        class Config:
            export_overlays = ()

        prepared = prepare(Config(), False, "", "60")
        assert "fps=60" in prepared.render_key
        assert prepared.settings["fps"] == "60"


class TestRunnerCommand:
    def _graph(self) -> FilterGraph:
        return FilterGraph(filter_complex="[0:v]null[v]", video_label="v",
                           audio_label=None, inputs=["in.mp4"])

    def test_选了帧率才加_r(self, tmp_path):
        command = _build_command(self._graph(), tmp_path / "o.mp4", "libx264", None,
                                 "60")
        index = command.index("-r")
        assert command[index + 1] == "60"
        assert "cfr" in command
        assert command.index("-fps_mode") == index + 2

    def test_没选帧率命令行不变(self, tmp_path):
        command = _build_command(self._graph(), tmp_path / "o.mp4", "libx264", None)
        assert "-r" not in command
        assert "-fps_mode" not in command

    def test_29点97写成分数传给_ffmpeg(self, tmp_path):
        command = _build_command(self._graph(), tmp_path / "o.mp4", "libx264", None,
                                 "30000/1001")
        assert command[command.index("-r") + 1] == "30000/1001"


class _Renderer4:
    """和 FFmpegRenderer 同签名（第 4 个参数是成片帧率）。"""

    def __init__(self):
        self.fps_args: list = []

    def __call__(self, plan, graph, output, output_fps=None):
        self.fps_args.append(output_fps)
        output.write_bytes(b"fake video")
        return RenderOutcome(elapsed_sec=1.0, size_bytes=8)


class TestServiceFrames:
    def _render(self, tmp_path, output_fps=None):
        renderer = _Renderer4()
        result = render_project(
            timeline(), tmp_path / "out",
            library_factory=lambda ids: make_resolver(),
            probe=FakeProbe(dict(DETAILS)),
            build_graph=lambda plan, base, paths: "假图",
            renderer=renderer, output_fps=output_fps)
        return result, renderer

    def test_默认按工程帧率出片(self, tmp_path):
        result, renderer = self._render(tmp_path)

        assert result.frames == 600
        assert result.fps == "30"
        assert renderer.fps_args == [None]

    def test_导出60fps_帧数翻倍且把帧率交给渲染器(self, tmp_path):
        result, renderer = self._render(tmp_path, Fraction(60))

        assert result.frames == 1200
        assert result.fps == "60"
        assert renderer.fps_args == ["60"]

    def test_导出帧率和工程一样_不多此一举(self, tmp_path):
        result, renderer = self._render(tmp_path, Fraction(30))

        assert result.frames == 600
        assert result.fps == "30"
        assert renderer.fps_args == [None]


class TestNtscBgm:
    def test_29点97的_BGM_不再_float崩(self):
        """探测给的是 "30000/1001" 字符串；旧代码 float() 它直接 ValueError。"""
        details = MediaDetails(width=1080, height=1920, frame_count=900,
                               has_audio=True, has_video=True, fps="30000/1001")

        frames = _material_frames(details, Fraction(30))

        assert frames == 900

    def test_普通30fps_BGM_和旧结果一样(self):
        details = MediaDetails(width=0, height=0, frame_count=100,
                               has_audio=True, has_video=False, fps="30")

        # 旧实现：int((100 - 0.5) / 30 * 25) = 82
        assert _material_frames(details, Fraction(25)) == 82


class TestExportJobFps:
    def test_一键出片把画面设置_帧率_画布_都传进渲染请求(self, monkeypatch):
        """手动导出走的是 export-job：它重建 RenderExportRequest，画面设置一个都不能丢。"""
        from types import SimpleNamespace

        from server.api import export_job

        captured: dict = {}

        class Repo:
            def get(self, project_id):
                return SimpleNamespace(version=1)

            def set_status(self, project_id, value):
                pass

        state = SimpleNamespace(repository=Repo())

        def fake_run_export(state_, record, body, frame_progress=None):
            captured["fps"] = body.fps
            captured["canvas"] = (body.canvas_w, body.canvas_h)
            captured["progress"] = callable(frame_progress)
            return SimpleNamespace(model_dump=lambda: {"fps": body.fps})

        monkeypatch.setattr(export_job, "_run_export", fake_run_export)
        body = SimpleNamespace(filename="", folder="", logo=False, warning="",
                               fps="60", canvas_w=720, canvas_h=1280,
                               apply_plan=False, rebuild_subtitles=False,
                               job_id="")

        result = export_job.run_export_job(state, "prj_1", body, lambda *args: None)

        assert captured["fps"] == "60"
        # 老 bug：重建请求时丢画布 → 导出弹窗选"导出尺寸"实际不生效
        assert captured["canvas"] == (720, 1280)
        assert result["render"]["fps"] == "60"
