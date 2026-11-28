"""P3：预览 / 出片字幕可见性一致性（真实工程 fixture）。

同一份时间轴、同一个可见性规则（`subtitle_visibility`）：
- 普通换空镜工程：空镜区间外的行，出片 `subtitle_lines_of` 和预览 `preview.ass`
  都不出现；跨接缝的行两边都出现，文本/起止一致。
- 数字人工程 / 没有 broll 的纯字幕工程：整轨字幕，两边都在。

出片侧用 `subtitle_lines_of`（`subtitle_spec` 内部就是调它）；预览侧真的发
`POST /api/subtitles/preview.ass`。ASS 只有厘秒精度，把预览时间按
`round(cs * fps / 100)` 换回帧号后与出片逐行比。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.render.subtitle_track import subtitle_lines_of
from server.domain.timeline import Timeline
from server.infra.config import AppConfig

FIXTURES = Path(__file__).resolve().parent / "golden" / "real_projects"


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.timeline.json").read_text(encoding="utf-8"))


def broll_ranges(data: dict) -> list[list[int]]:
    return [[int(item["start_frame"]), int(item["end_frame"])]
            for item in data["brolls"]]


def overlaps(line: dict, start: int, end: int) -> bool:
    return int(line["start_frame"]) < end and start < int(line["end_frame"])


def outside_texts(data: dict) -> set[str]:
    """完全不在任何空镜区间里的行（普通工程不该烧的那批）。"""
    ranges = broll_ranges(data)
    return {str(line["text"]) for line in data["subtitles"]["lines"]
            if not any(overlaps(line, start, end) for start, end in ranges)}


def text_at(cues: list[dict], frame: int) -> set[str]:
    return {cue["text"] for cue in cues
            if cue["start_frame"] <= frame < cue["end_frame"]}


def _ass_cs(text: str) -> int:
    hours, minutes, rest = text.strip().split(":")
    seconds, centis = rest.split(".")
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 100 + int(centis)


def parse_ass_cues(ass: str, fps: float) -> list[dict]:
    """ASS 的 Dialogue → {text, start_frame, end_frame}（厘秒四舍五入回帧）。

    Text 里的 `{...}` 覆盖标签（颜色/位置等）要剥掉再比文字，预览和出片那部分
    由 test_preview_export_structure 单独守。
    """
    cues = []
    for row in ass.splitlines():
        if not row.startswith("Dialogue:"):
            continue
        fields = row.removeprefix("Dialogue:").strip().split(",", 9)
        text = re.sub(r"\{[^}]*\}", "", fields[9]).strip()
        cues.append({
            "start_frame": round(_ass_cs(fields[1]) * fps / 100),
            "end_frame": round(_ass_cs(fields[2]) * fps / 100),
            "text": text,
        })
    return cues


def render_cues(data: dict) -> list[dict]:
    timeline = Timeline.from_dict(data)
    lines = subtitle_lines_of(timeline, canvas=(1080, 1920), warnings=[])
    return [{"start_frame": int(line.start_frame),
             "end_frame": int(line.end_frame),
             "text": line.text.strip()} for line in lines]


def preview_cues(client: TestClient, data: dict, *, with_ranges: bool,
                 digital: bool = False) -> list[dict]:
    body = {"subtitles": data["subtitles"], "canvas": data["canvas"],
            "fps": str(data["fps"])}
    if with_ranges:
        body["broll_ranges"] = broll_ranges(data)
    if digital:
        body["digital_track"] = True
    response = client.post("/api/subtitles/preview.ass", json=body)
    assert response.status_code == 200, response.text
    return parse_ass_cues(response.json()["ass"], float(data["fps"]))


def as_tuples(cues: list[dict]) -> set[tuple[int, int, str]]:
    return {(cue["start_frame"], cue["end_frame"], cue["text"]) for cue in cues}


@pytest.fixture(scope="module")
def client(tmp_path_factory) -> TestClient:
    root = tmp_path_factory.mktemp("visibility_consistency")
    config = AppConfig(projects_dir=root / "projects",
                       library_dir=root / "library",
                       output_dir=root / "output")
    return TestClient(create_app(config, encoder="libx264"))


class TestReworkProject:
    """rework_9x27：9 段空镜 / 28 行，其中 1 行在空镜间隙里（880–920）。"""

    def test_区间外行两边都不出现(self, client):
        data = load("rework_9x27")
        outside = outside_texts(data)
        assert outside  # fixture 里确实有区间外行

        burned = {cue["text"] for cue in render_cues(data)}
        previewed = {cue["text"] for cue in preview_cues(client, data, with_ranges=True)}

        assert burned.isdisjoint(outside)
        assert previewed.isdisjoint(outside)

    def test_可见行文本和起止两边逐行一致(self, client):
        data = load("rework_9x27")

        burned = render_cues(data)
        previewed = preview_cues(client, data, with_ranges=True)

        assert as_tuples(burned) == as_tuples(previewed)

    def test_跨接缝行两边都在(self, client):
        data = load("rework_9x27")
        ranges = broll_ranges(data)
        seams = [line for line in data["subtitles"]["lines"]
                 if any(start < int(line["start_frame"]) < end or
                        start < int(line["end_frame"]) < end
                        for start, end in ranges)]
        assert seams

        burned = {cue["text"] for cue in render_cues(data)}
        previewed = {cue["text"] for cue in preview_cues(client, data, with_ranges=True)}
        for line in seams:
            assert line["text"] in burned
            assert line["text"] in previewed

    def test_同一帧看到的行两边一致(self, client):
        data = load("rework_9x27")
        burned = render_cues(data)
        previewed = preview_cues(client, data, with_ranges=True)

        # 空镜里、跨接缝处、空镜间隙（区间外行所在）三个位置各看一帧
        for frame in (130, 900, 1000):
            assert text_at(burned, frame) == text_at(previewed, frame)


class TestDigitalHumanProject:
    """数字人：字幕整轨，空档里的行也要烧。"""

    def test_空档里的行两边都烧(self, client):
        data = load("digital_human")
        outside = outside_texts(data)
        assert outside

        burned = {cue["text"] for cue in render_cues(data)}
        previewed = {cue["text"] for cue in preview_cues(
            client, data, with_ranges=True, digital=True)}

        assert outside <= burned
        assert outside <= previewed

    def test_整轨两边一致(self, client):
        data = load("digital_human")

        burned = render_cues(data)
        previewed = preview_cues(client, data, with_ranges=True, digital=True)

        assert len(burned) == len(data["subtitles"]["lines"])
        assert as_tuples(burned) == as_tuples(previewed)


class TestNoBrollProject:
    """没有空镜的纯字幕工程：整轨烧。"""

    def test_整轨两边一致(self, client):
        data = load("no_broll_subtitles")

        burned = render_cues(data)
        previewed = preview_cues(client, data, with_ranges=False)

        assert len(burned) == len(data["subtitles"]["lines"])
        assert as_tuples(burned) == as_tuples(previewed)
