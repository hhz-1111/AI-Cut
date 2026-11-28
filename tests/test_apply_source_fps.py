"""工程帧率与源片帧率（2026-11-14 用户决定：**新工程帧率 = 源片帧率**）。

这里锁四组事：
  1. `apply_source`：新工程（还没有任何内容）第一次指定源片时，工程 fps 跟着源片；
     已有内容/再次换源片不改；`CUT_PROJECT_FPS_FROM_SOURCE=0` 退回固定 30；
  2. 渲染 graph：旧工程/帧率不一致的工程仍按"工程帧 → 源帧"换算、按工程 fps 归一化，
     逐字节滤镜串不变；
  3. 计划/文案：源帧 ↔ 工程帧换算（采纳边界、字幕生成）；帧率相同恒等；
  4. 真渲染（render 标记）：25fps 新工程出 50 帧 / 2.0s、音画同步；导出选 60fps
     出 120 帧 / 同样 2.0s；已有内容的老工程保持 30fps（60 帧）；29.97 源片不崩。

检测/配镜的时间基准在 `matching_pipeline._source`（源 fps），用假 state 断言。
"""

import subprocess
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import FakeProbe, make_resolver
from server.api import create_app
from server.domain.render.assets import MediaDetails
from server.domain.render.models import BaseSpec, Canvas, RenderPlan
from server.domain.render.rules import TimelineToPlanError
from server.domain.render.sources import apply_source
from server.domain.timeline import Timeline
from server.domain.timeline.fps_convert import (
    plan_at_fps,
    scale_frame,
    script_at_fps,
)
from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import subtitle_lines
from server.infra.config import AppConfig
from server.infra.render.graph import _base_video_chain
from server.infra.media import find_ffmpeg
from server.infra.project.layout import output_dir as draft_output_dir

OLD_BASE_CHAIN = (
    "[0:v]trim=end_frame=1734,setpts=PTS-STARTPTS,"
    "scale=720:1280:force_original_aspect_ratio=decrease,"
    "pad=720:1280:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[v_base]"
)


def _empty_timeline(fps: str = "30") -> dict:
    return {"schema_version": "2.0", "project_id": "", "fps": fps,
            "duration_frames": 0, "canvas": {}, "base": {}, "brolls": [],
            "subtitles": {"enabled": False, "lines": []}, "audio_tracks": []}


def _fake_source(fps: str = "25", frames: int = 1445, start: int = 0) -> Timeline:
    details = {"ast_base": MediaDetails(width=720, height=1280, frame_count=frames,
                                        has_audio=True, has_video=True, fps=fps)}
    timeline = Timeline.from_dict(_empty_timeline())
    return apply_source(timeline, "ast_base", make_resolver(),
                        FakeProbe(details), start)


def _plan(frame_count: int = 1734, start: int = 0, fps=Fraction(30, 1),
          source_fps: float = 0.0) -> RenderPlan:
    return RenderPlan(
        canvas=Canvas(720, 1280), fps=Fraction(fps),
        base=BaseSpec(source_index=0, width=720, height=1280,
                      frame_count=frame_count, start_frame=start,
                      has_audio=False, source_fps=source_fps))


def _base_chain(plan: RenderPlan) -> str:
    steps: list[str] = []
    _base_video_chain(plan, steps)
    return steps[0]


class TestApplySource:
    def test_新工程25fps源_工程帧率跟着源片(self):
        timeline = _fake_source("25", 1445)

        assert timeline.fps == Fraction(25, 1)
        assert timeline.duration_frames == 1445
        assert timeline.base["in_frame"] == 0
        assert timeline.base["out_frame"] == 1445
        assert timeline.base["source_fps"] == "25"

    def test_新工程30fps源_时长都是源帧数(self):
        timeline = _fake_source("30", 900)

        assert timeline.fps == Fraction(30, 1)
        assert timeline.duration_frames == 900
        assert timeline.base["source_fps"] == "30"

    def test_29点97源_帧率写成分数_时长精确(self):
        """900 帧 @30000/1001 = 30.03 秒；工程 fps 相同，时长必须正好 900 帧。"""
        timeline = _fake_source("29.97", 900)

        assert str(timeline.fps) == "30000/1001"
        assert timeline.base["source_fps"] == "30000/1001"
        assert timeline.duration_frames == 900

    def test_已有内容的老工程_换源片不改帧率(self):
        """帧号是工程帧口径：已有空镜/字幕时改 fps 等于把它们全错位，绝不改。"""
        timeline = Timeline.from_dict(_empty_timeline("25"))
        timeline.brolls = []
        timeline.subtitles = {"enabled": True,
                              "lines": [{"id": "se_1", "start_frame": 10,
                                         "end_frame": 20, "text": "老字幕"}]}

        details = {"ast_base": MediaDetails(width=720, height=1280, frame_count=900,
                                            has_audio=True, has_video=True, fps="30")}
        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(details), 0)

        assert timeline.fps == Fraction(25, 1)
        # 900 帧 @30 = 30 秒 → 25fps 下 750 帧
        assert timeline.duration_frames == 750

    def test_再次换源片不改帧率(self):
        timeline = _fake_source("25", 900)
        assert timeline.fps == Fraction(25, 1)

        details = {"ast_base": MediaDetails(width=720, height=1280, frame_count=600,
                                            has_audio=True, has_video=True, fps="30")}
        apply_source(timeline, "ast_base", make_resolver(), FakeProbe(details), 0)

        assert timeline.fps == Fraction(25, 1)  # 还是 25，不跟第二条源片
        assert timeline.duration_frames == 500

    def test_开关关掉退回固定30(self, monkeypatch):
        monkeypatch.setenv("CUT_PROJECT_FPS_FROM_SOURCE", "0")

        timeline = _fake_source("25", 1445)

        assert timeline.fps == Fraction(30, 1)
        assert timeline.duration_frames == 1734

    def test_起点按工程帧算(self):
        timeline = _fake_source("25", 1445, start=300)

        assert timeline.base["in_frame"] == 300
        assert timeline.base["out_frame"] == 1445
        assert timeline.duration_frames == 1145

    def test_起点越界说人话(self):
        with pytest.raises(TimelineToPlanError) as err:
            _fake_source("25", 1445, start=1445)

        assert "超出了片子长度" in str(err.value)


class TestBaseVideoChain:
    def test_同帧率_滤镜串和旧版逐字节一致(self):
        plan = _plan(frame_count=1734, fps=Fraction(30, 1), source_fps=0.0)

        assert _base_chain(plan) == OLD_BASE_CHAIN

    def test_缺source_fps字段_等于同帧率(self):
        without = _plan(frame_count=100, fps=Fraction(25, 1), source_fps=0.0)
        same = _plan(frame_count=100, fps=Fraction(25, 1), source_fps=25.0)

        assert _base_chain(without) == _base_chain(same)

    def test_25源30工程_trim换源帧并归一化(self):
        """旧工程/帧率不一致的工程仍走这条换算：25fps 源 + 30fps 工程。"""
        plan = _plan(frame_count=1734, fps=Fraction(30, 1), source_fps=25.0)

        chain = _base_chain(plan)

        assert chain == (
            "[0:v]trim=end_frame=1445,setpts=PTS-STARTPTS,"
            "fps=30,setpts=PTS-STARTPTS,trim=end_frame=1734,setpts=PTS-STARTPTS,"
            "scale=720:1280:force_original_aspect_ratio=decrease,"
            "pad=720:1280:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[v_base]")

    def test_起点非零_两头都换源帧(self):
        plan = _plan(frame_count=600, start=300, fps=Fraction(30, 1),
                     source_fps=25.0)

        chain = _base_chain(plan)

        assert "trim=start_frame=250:end_frame=750" in chain


class TestFrameConvert:
    def test_四舍五入不截断(self):
        assert scale_frame(1445, 25, 30) == 1734
        assert scale_frame(100, 25, 30) == 120
        assert scale_frame(10, 30, 25) == 8

    def test_计划换算只动位置帧不动素材偏移(self):
        plan = {"fps": 25.0, "total_frames": 1445,
                "segments": [{"start_frame": 100, "end_frame": 200,
                              "pieces": [{"start_frame": 100, "end_frame": 150,
                                          "src_in_frame": 42}]}]}

        moved = plan_at_fps(plan, Fraction(25, 1), Fraction(30, 1))

        assert moved["fps"] == 30.0
        assert moved["total_frames"] == 1734
        assert moved["segments"][0]["start_frame"] == 120
        assert moved["segments"][0]["pieces"][0]["end_frame"] == 180
        assert moved["segments"][0]["pieces"][0]["src_in_frame"] == 42

    def test_同帧率原样返回对象(self):
        plan = {"fps": 25.0, "segments": []}

        assert plan_at_fps(plan, Fraction(25, 1), Fraction(25, 1)) is plan

    def test_文案换算(self):
        script = VideoScript("ast", (Caption(100, 200, "一句话"),))

        moved = script_at_fps(script, Fraction(25, 1), Fraction(30, 1))

        assert (moved.captions[0].start_frame, moved.captions[0].end_frame) == (120, 240)
        assert script_at_fps(script, Fraction(25, 1), Fraction(25, 1)) is script

    def test_字幕生成落在工程帧(self):
        script = VideoScript("ast", (Caption(100, 200, "一句话"),))
        moved = script_at_fps(script, Fraction(25, 1), Fraction(30, 1))

        lines = subtitle_lines(moved, [(0, 300)], 30)

        assert lines and lines[0]["start_frame"] == 120

    def test_素材帧数按素材帧率换到工程帧(self):
        from server.api.apply_materials import _project_frames

        details = MediaDetails(width=1080, height=1920, frame_count=100,
                               has_audio=False, fps="25")

        assert _project_frames(details, 30.0) == 120
        assert _project_frames(details, 25.0) == 100
        assert _project_frames(details, 0.0) == 100


class TestDetectionTimeBase:
    def test_检测用源片帧率不是工程帧率(self):
        from server.api.matching_pipeline import _source

        class State:
            probe = FakeProbe({"ast_base": MediaDetails(
                width=720, height=1280, frame_count=1445,
                has_audio=True, fps="25")})
            library_factory = staticmethod(lambda ids: make_resolver())

        timeline = Timeline.from_dict(_empty_timeline("30"))
        timeline.base = {"asset_id": "ast_base"}

        path, fps, total = _source(State(), timeline)

        assert fps == Fraction(25, 1) and total == 1445


# ---------- 真渲染 ----------

def _make_clip(target: Path, frames: int = 50, rate: str = "25") -> Path:
    length = frames * 1001 / 30000 if rate == "30000/1001" else frames / float(rate)
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi", "-i",
               f"color=c=0xFFCC00:s=360x640:d={length}:r={rate}",
               "-f", "lavfi", "-i",
               f"sine=frequency=440:duration={length + 0.2}:sample_rate=48000",
               "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
               "-shortest", str(target)]
    subprocess.run(command, capture_output=True, check=True)
    return target


def _audio_seconds(path: Path) -> float:
    done = subprocess.run(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-i", str(path),
         "-map", "0:a:0", "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
        capture_output=True, check=True)
    return len(done.stdout) / 2 / 48000


@pytest.fixture(scope="module")
def render_client(tmp_path_factory) -> TestClient:
    root = tmp_path_factory.mktemp("fps_render")
    library = root / "library"
    library.mkdir()
    _make_clip(library / "ast_src25.mp4")
    _make_clip(library / "ast_src2997.mp4", rate="30000/1001")
    config = AppConfig(projects_dir=root / "projects", library_dir=library,
                       output_dir=root / "output")
    return TestClient(create_app(config, encoder="libx264"))


def _project_with_source(client: TestClient, asset_id: str = "ast_src25",
                         timeline: dict | None = None) -> tuple[str, dict]:
    project = client.post("/api/projects", json={
        "title": f"fps-{asset_id}",
        "timeline": timeline or _empty_timeline("30")}).json()
    response = client.post(f"/api/projects/{project['id']}/source",
                           json={"asset_id": asset_id, "start_frame": 0})
    assert response.status_code == 200, response.text
    return project["id"], response.json()


def _render(client: TestClient, project_id: str, body: dict | None = None):
    response = client.post(f"/api/projects/{project_id}/render", json=body or {})
    assert response.status_code == 200, response.text
    output = draft_output_dir(client.app.state.config.projects_dir, project_id) / "output.mp4"
    return response.json(), output


@pytest.mark.render
class TestRealRender:
    def test_25fps源_新工程按25出片50帧2秒(self, render_client):
        project_id, body = _project_with_source(render_client)
        assert body["fps"] == "25"
        assert body["duration_frames"] == 50

        rendered, output = _render(render_client, project_id)

        assert rendered["fps"] == "25"
        assert rendered["frames"] == 50
        details = render_client.app.state.probe.details_of(output)
        assert details.frame_count == 50
        assert details.fps == "25"
        assert abs(_audio_seconds(output) - 2.0) < 0.05

    def test_导出选60fps_帧数翻倍时长不变(self, render_client):
        """导出帧率只换输出端：120 帧 / 2 秒，音轨不动。"""
        project_id, _ = _project_with_source(render_client)

        rendered, output = _render(render_client, project_id, {"fps": "60"})

        assert rendered["fps"] == "60"
        assert rendered["frames"] == 120
        details = render_client.app.state.probe.details_of(output)
        assert details.frame_count == 120
        assert details.fps == "60"
        assert abs(_audio_seconds(output) - 2.0) < 0.05

    def test_导出帧率记进成片元数据(self, render_client):
        project_id, _ = _project_with_source(render_client)
        _render(render_client, project_id, {"fps": "60"})

        output = render_client.get(f"/api/projects/{project_id}").json()["output"]

        assert output["fps"] == "60"
        assert output["settings"]["fps"] == "60"
        assert "fps=60" in output["render_key"]

    def test_已有内容的老工程不迁移_仍按30出60帧(self, render_client):
        """老工程（base 已指定过源片 = 有内容）换源片不改 fps：25fps 源 2 秒 → 30fps 60 帧。"""
        legacy = _empty_timeline("30")
        legacy["base"] = {"asset_id": "ast_src25"}
        project_id, body = _project_with_source(render_client, timeline=legacy)
        assert body["fps"] == "30"
        assert body["duration_frames"] == 60

        rendered, output = _render(render_client, project_id)

        assert rendered["fps"] == "30"
        assert rendered["frames"] == 60
        details = render_client.app.state.probe.details_of(output)
        assert details.frame_count == 60
        assert abs(_audio_seconds(output) - 2.0) < 0.05

    def test_29点97源片不崩_成片帧率是分数(self, render_client):
        project_id, body = _project_with_source(render_client, "ast_src2997")
        assert body["fps"] == "30000/1001"
        assert body["duration_frames"] == 50

        rendered, output = _render(render_client, project_id)

        assert rendered["fps"] == "30000/1001"
        assert rendered["frames"] == 50
        details = render_client.app.state.probe.details_of(output)
        assert str(details.fps) == "30000/1001"
        assert abs(_audio_seconds(output) - 50 * 1001 / 30000) < 0.06
