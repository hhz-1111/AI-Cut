"""真渲一条带切点的短片：验证成片时长、画面顺序、有没有把删掉的段渲进来。

源片是三段纯色（青 → 橙 → 品红，各 1 秒），剪辑只留第一段和第三段：
  · 成片必须是 2 秒（60 帧），不是源片的 3 秒；
  · 第 10 帧是青、第 45 帧是品红 —— 顺序对、每段都从对的源片位置开始；
  · 整片任何一帧都不该是橙色（删掉的那段要是漏渲进来，一眼就量出来）；
  · 音轨也必须是 2 秒（音画同长，总时长不变）。
"""

import subprocess

import pytest
from fastapi.testclient import TestClient

from golden.pixel import frame_shows, read_frame, parse_color, color_near
from server.api import create_app
from server.infra.config import AppConfig
from server.infra.media import find_ffmpeg, probe
from server.infra.project.layout import output_dir as draft_output_dir

SIZE = (360, 640)
CYAN = "00CCFF"
ORANGE = "FF8800"
MAGENTA = "FF00FF"
SOURCE_FRAMES = 90


def _empty_timeline() -> dict:
    return {"schema_version": "2.0", "project_id": "", "fps": "30",
            "duration_frames": 0, "canvas": {}, "base": {}, "brolls": [],
            "subtitles": {"enabled": False, "lines": []}, "audio_tracks": []}


def _make_three_tone(target, encoder) -> None:
    """青 1 秒 + 橙 1 秒 + 品红 1 秒，带正弦音轨。"""
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y"]
    for color in (CYAN, ORANGE, MAGENTA):
        command += ["-f", "lavfi",
                    "-i", f"color=c=0x{color}:s={SIZE[0]}x{SIZE[1]}:d=1:r=30"]
    command += ["-f", "lavfi", "-i", "sine=frequency=440:duration=3:sample_rate=48000"]
    command += ["-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
                "-map", "[v]", "-map", "3:a"]
    command += encoder.args
    command += ["-g", "15", "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
                "-shortest", str(target)]
    subprocess.run(command, capture_output=True, check=True)


@pytest.fixture(scope="module")
def render_client(tmp_path_factory, encoder) -> TestClient:
    root = tmp_path_factory.mktemp("clips_render")
    library = root / "library"
    library.mkdir()
    _make_three_tone(library / "ast_three.mp4", encoder)
    config = AppConfig(projects_dir=root / "projects", library_dir=library,
                       output_dir=root / "output")
    return TestClient(create_app(config, encoder=encoder.name))


def _edited_project(client: TestClient) -> str:
    """建工程 → 指定源片 → 只留第 1、3 段（删掉中间那 1 秒橙）。"""
    project = client.post("/api/projects", json={
        "title": "剪辑渲染", "timeline": _empty_timeline()}).json()
    source = client.post(f"/api/projects/{project['id']}/source",
                         json={"asset_id": "ast_three", "start_frame": 0})
    assert source.status_code == 200, source.text
    version = client.get(f"/api/projects/{project['id']}").json()["version"]

    saved = client.post(f"/api/projects/{project['id']}/clips", json={
        "version": version,
        "clips": [
            {"timeline_start": 0, "timeline_end": 30, "source_in": 0,
             "source_out": 30},
            {"timeline_start": 30, "timeline_end": 60, "source_in": 60,
             "source_out": 90},
        ]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["duration_frames"] == 60
    return project["id"]


def _has_orange(output) -> bool:
    """整片扫一遍看有没有橙色（删掉的那段）。"""
    target = parse_color(ORANGE)
    for index in range(0, 60, 10):
        raw = read_frame(output, index, SIZE)
        if any(color_near((raw[offset], raw[offset + 1], raw[offset + 2]), target)
               for offset in range(0, len(raw), 3)):
            return True
    return False


@pytest.mark.render
class Test带切点真渲染:
    def test_成片时长画面顺序音轨都对(self, render_client):
        project_id = _edited_project(render_client)

        response = render_client.post(f"/api/projects/{project_id}/render")
        assert response.status_code == 200, response.text
        assert response.json()["frames"] == 60

        output = draft_output_dir(render_client.app.state.config.projects_dir,
                                  project_id) / "output.mp4"
        facts = probe(output)
        assert facts.video.duration_sec == pytest.approx(2.0, abs=0.1)
        assert facts.audio is not None
        assert facts.audio.duration_sec == pytest.approx(2.0, abs=0.1)

        assert frame_shows(output, 10, SIZE, CYAN)
        assert frame_shows(output, 45, SIZE, MAGENTA)
        assert not _has_orange(output), "删掉的橙色段漏渲进成片了"
