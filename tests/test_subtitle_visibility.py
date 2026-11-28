"""P0-D：字幕可见性统一（出片 / 预览只烧空镜区间内的字幕）。

规则（见 `domain/render/subtitle_visibility.py`）：
- 普通换空镜工程：只保留与 `brolls` 并集有交的行（半开区间；相交就整行保留）
- 数字人工程（`meta.digital_task_id`）/ 没有 `brolls` 的工程：整轨保留
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import convert as _convert
from golden.timeline_fixture import timeline as _timeline
from server.api import create_app
from server.domain.render.subtitle_visibility import (
    broll_ranges_of,
    filter_lines,
    visible_raw_lines,
    visible_subtitles,
)
from server.domain.timeline import Timeline
from server.infra.config import AppConfig

DEFAULT_BROLL = [{
    "id": "br_1", "start_frame": 100, "end_frame": 160,
    "asset": {"asset_id": "ast_broll", "src_in_frame": 30},
    "fit": {"mode": "cover_crop"},
}]


def line(start: int, end: int, text: str = "字幕") -> dict:
    return {"id": f"s_{start}_{end}", "start_frame": start, "end_frame": end,
            "text": text}


def subtitles(*lines: dict) -> dict:
    return {"enabled": True, "lines": list(lines)}


def project(lines, *, digital: bool = False, brolls=None):
    meta = {"digital_task_id": "dh_test"} if digital else {}
    return _timeline(meta=meta, subtitles=subtitles(*lines),
                     brolls=DEFAULT_BROLL if brolls is None else brolls)


def ass_text(tmp_path) -> str:
    return (tmp_path / "subtitle.ass").read_text(encoding="utf-8")


@pytest.fixture()
def client(tmp_path) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    return TestClient(create_app(config))


def preview(client, lines, **extra):
    body = {"subtitles": subtitles(*lines),
            "canvas": {"w": 1080, "h": 1920}, "fps": "30"}
    body.update(extra)
    return client.post("/api/subtitles/preview.ass", json=body).json()


class TestFilterLines:
    def test_区间外的行不要_相交的整行保留(self):
        raw = [line(0, 60, "外面"), line(60, 160, "跨左"), line(100, 160, "里面"),
               line(160, 200, "贴右边"), line(170, 180, "外面2")]

        kept = filter_lines(raw, [(100, 160)])

        assert [item["text"] for item in kept] == ["跨左", "里面"]

    def test_半开区间_贴端点不算相交(self):
        raw = [line(60, 100, "正好到起点"), line(160, 200, "正好从终点起")]

        assert filter_lines(raw, [(100, 160)]) == []

    def test_数字人或没有空镜区间就整轨保留(self):
        raw = [line(0, 60), line(200, 260)]

        assert filter_lines(raw, [(100, 160)], digital=True) == raw
        assert filter_lines(raw, [], digital=False) == raw

    def test_broll_ranges_of_认_dict_和对象(self):
        assert broll_ranges_of([{"start_frame": 10, "end_frame": 20}]) == [(10, 20)]
        timeline = Timeline.from_dict({
            "project_id": "prj_000000000000", "fps": "30", "duration_frames": 300,
            "canvas": {"w": 720, "h": 1280}, "base": {}, "subtitles": {},
            "brolls": [{"id": "br_1", "start_frame": 30, "end_frame": 60,
                        "asset": {}}], "audio_tracks": [],
        })
        assert broll_ranges_of(timeline.brolls) == [(30, 60)]


class TestVisibleRawLines:
    def test_普通工程只看空镜区间内的行(self):
        timeline = project([line(0, 60, "外面"), line(120, 180, "跨右")])

        assert [item["text"] for item in visible_raw_lines(timeline)] == ["跨右"]

    def test_数字人整轨保留(self):
        timeline = project([line(0, 60, "外面")], digital=True)

        assert [item["text"] for item in visible_raw_lines(timeline)] == ["外面"]

    def test_没有空镜的纯字幕工程整轨保留(self):
        timeline = project([line(0, 60, "整轨")], brolls=[])

        assert [item["text"] for item in visible_raw_lines(timeline)] == ["整轨"]

    def test_可见_subtitles_不改原来的草稿(self):
        raw = subtitles(line(0, 60, "外面"), line(100, 160, "里面"))

        filtered = visible_subtitles(raw, [[100, 160]])

        assert [item["text"] for item in filtered["lines"]] == ["里面"]
        assert len(raw["lines"]) == 2


class TestRenderAss:
    def test_普通工程_区间外的行不进_ASS(self, tmp_path):
        result = _convert(project([line(0, 60, "空镜外字幕"),
                                   line(120, 140, "空镜内字幕")]), tmp_path)

        content = ass_text(tmp_path)
        assert result.plan.subtitles is not None
        assert "空镜内字幕" in content
        assert "空镜外字幕" not in content

    def test_跨接缝的行整行保留(self, tmp_path):
        _convert(project([line(60, 160, "跨接缝整句")]), tmp_path)

        assert "跨接缝整句" in ass_text(tmp_path)

    def test_数字人整轨烧(self, tmp_path):
        _convert(project([line(0, 60, "整轨第一句"), line(300, 360, "整轨第二句")],
                         digital=True), tmp_path)

        content = ass_text(tmp_path)
        assert "整轨第一句" in content
        assert "整轨第二句" in content

    def test_没有空镜_整轨烧(self, tmp_path):
        _convert(project([line(0, 60, "纯字幕工程")], brolls=[]), tmp_path)

        assert "纯字幕工程" in ass_text(tmp_path)


class TestPreviewAss:
    def test_带区间时只留相交的行(self, client):
        data = preview(client, [line(0, 60, "空镜外预览"),
                                line(120, 180, "空镜内预览")],
                       broll_ranges=[[100, 160]])

        assert "空镜内预览" in data["ass"]
        assert "空镜外预览" not in data["ass"]

    def test_数字人预览整轨保留(self, client):
        data = preview(client, [line(0, 60, "数字人在外面")],
                       broll_ranges=[[100, 160]], digital_track=True)

        assert "数字人在外面" in data["ass"]

    def test_不传区间沿用旧行为_整轨保留(self, client):
        data = preview(client, [line(0, 60, "老调用整轨"),
                                line(120, 140, "老调用第二行")])

        assert "老调用整轨" in data["ass"]
        assert "老调用第二行" in data["ass"]
