"""apply_subtitles 落盘：逐行量测写进时间轴；老样式重测、手动样式不动。"""

from types import SimpleNamespace

import pytest

from server.api import apply_support, apply_subtitles
from server.domain.render.assets import AssetNotFound
from server.domain.timeline import Timeline
from server.domain.video.script import Caption, VideoScript
from server.infra.subtitle import style_measure
from server.infra.video.script_reader import save_scripts


class FakeLibrary:
    def __init__(self, path) -> None:
        self.path = path

    def path_of(self, asset_id: str):
        if self.path is None:
            raise AssetNotFound(f"找不到素材 {asset_id}")
        return self.path


def state_with(tmp_path, path=None, measurer=None):
    cache = tmp_path / "video_scripts.json"
    return SimpleNamespace(
        config=SimpleNamespace(style_probe={}, fonts_dir=None),
        library_factory=lambda ids: FakeLibrary(path),
        style_measurer=measurer,
    ), cache


def script_with(*rows) -> VideoScript:
    return VideoScript(asset_id="sample_v01", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text) for start, end, text in rows))


def patch_scripts(monkeypatch, cache, script: VideoScript) -> None:
    save_scripts(cache, {"sample_v01": script})
    monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", cache)


def timeline_dict(lines=None, style=None, style_source=None) -> dict:
    subtitles = {"enabled": bool(lines), "lines": lines or []}
    if style:
        subtitles["style"] = style
    if style_source:
        subtitles["style_source"] = style_source
    return {"schema_version": "2.0", "project_id": "", "fps": "30",
            "duration_frames": 300, "canvas": {"w": 720, "h": 1280, "bg": "#000000"},
            "base": {"asset_id": "sample_v01"}, "brolls": [],
            "subtitles": subtitles, "audio_tracks": [], "image_overlays": []}


def sample(text, start, end, color="#FFD400", size=4.5, y=0.72,
           width_scale=1.0, spacing=0.0, pure=True) -> dict:
    return {"text": text, "start_frame": start, "end_frame": end,
            "color": color, "outline_color": "#000000", "size_pct": size,
            "position_x": 0.5, "position_y": y,
            "width_scale": width_scale, "letter_spacing_pct": spacing,
            "confidence": 0.9, "pure": pure}


def measurement(*samples, confidence=0.85) -> dict:
    return {"canvas": [720, 1280], "width_scale": 1.02,
            "letter_spacing_pct": 0.3, "confidence": confidence,
            "main": {"color": "#FFD400", "outline_color": "#000000",
                     "size_pct": 4.5, "position_x": 0.5, "position_y": 0.72},
            "samples": list(samples), "skipped": []}


def fake_measurer(value, calls=None):
    def measure(path, samples, *, fonts_dir=None, options=None):
        if calls is not None:
            calls.append(samples)
        return value
    return measure


BROLLS = [{"start_frame": 30, "end_frame": 90}]
SCRIPT = ((30, 45, "第一句"), (45, 60, "第二句"), (60, 75, "第三句"))


def run(tmp_path, monkeypatch, measurer, lines=None, style=None,
        source=None, mode="regenerate", style_source=None):
    path = source if source is not None else tmp_path / "source.mp4"
    if source is None:
        path.write_bytes(b"fake-video")
    state, cache = state_with(tmp_path, path, measurer)
    patch_scripts(monkeypatch, cache, script_with(*SCRIPT))
    timeline = Timeline.from_dict(timeline_dict(lines, style, style_source))
    return apply_subtitles.subtitles_for(state, timeline, BROLLS, mode)


def line_styles(subtitles) -> dict:
    return {str(row["id"]): row.get("style_override") or {}
            for row in subtitles.get("lines") or []}


class TestWriteMeasuredStyle:
    def test_逐行覆盖写进时间轴(self, tmp_path, monkeypatch):
        measurer = fake_measurer(measurement(
            sample("第一句", 30, 45),
            sample("第二句", 45, 60, color="#FFFFFF", size=6.7),
            sample("第三句", 60, 75)))
        subtitles, warning = run(tmp_path, monkeypatch, measurer)

        assert subtitles["style"]["color"] == "#FFD400"
        assert subtitles["style_source"]["kind"] == "measured"
        overrides = line_styles(subtitles)
        second = [row for row in subtitles["lines"] if row["text"] == "第二句"][0]
        assert overrides[second["id"]]["color"] == "#FFFFFF"
        assert overrides[second["id"]]["size_pct"] == subtitles["style"]["size_pct"]
        assert "按行对齐" in warning

    def test_量不准就退回全局样式并给提醒(self, tmp_path, monkeypatch):
        measurer = fake_measurer(measurement(sample("第一句", 30, 45, pure=False)))
        subtitles, warning = run(tmp_path, monkeypatch, measurer)

        assert "style" not in subtitles
        assert "花字" in warning

    def test_量测跑不起来不吭声_不影响出片(self, tmp_path, monkeypatch):
        def boom(path, samples, *, fonts_dir=None, options=None):
            raise style_measure.MeasureError("量不了")

        subtitles, warning = run(tmp_path, monkeypatch, boom)

        assert "style" not in subtitles
        assert warning == ""
        assert len(subtitles["lines"]) == 3

    def test_源片找不到就静默跳过(self, tmp_path, monkeypatch):
        state, cache = state_with(tmp_path, None, fake_measurer(measurement()))
        patch_scripts(monkeypatch, cache, script_with((30, 45, "第一句")))
        timeline = Timeline.from_dict(timeline_dict())
        subtitles, warning = apply_subtitles.subtitles_for(
            state, timeline, BROLLS, "regenerate")

        assert "style" not in subtitles
        assert warning == ""

    def test_量一次会缓存_编辑页重复保存不重花时间(self, tmp_path, monkeypatch):
        calls = []
        measurer = fake_measurer(measurement(
            sample("第一句", 30, 45), sample("第二句", 45, 60),
            sample("第三句", 60, 75)), calls=calls)
        state, cache = state_with(tmp_path, tmp_path / "source.mp4", measurer)
        (tmp_path / "source.mp4").write_bytes(b"fake-video")
        patch_scripts(monkeypatch, cache, script_with(*SCRIPT))
        timeline = Timeline.from_dict(timeline_dict())

        apply_subtitles.subtitles_for(state, timeline, BROLLS, "regenerate")
        apply_subtitles.subtitles_for(state, timeline, BROLLS, "regenerate")

        assert len(calls) == 1


class TestStyleSourceRules:
    def test_老工程有样式但没来源_自动重测替换(self, tmp_path, monkeypatch):
        calls = []
        measurer = fake_measurer(measurement(
            sample("第一句", 30, 45), sample("第二句", 45, 60)), calls=calls)
        legacy = {"font": "特黑体", "size_pct": 6.0, "color": "#FFD400"}
        subtitles, warning = run(tmp_path, monkeypatch, measurer, style=legacy,
                                 mode="regenerate")

        assert len(calls) == 1
        assert subtitles["style"]["size_pct"] == 4.5
        assert subtitles["style_source"]["kind"] == "measured"
        assert "旧版本" in warning or "原来" in warning

    def test_手动样式绝不覆盖(self, tmp_path, monkeypatch):
        def should_not_run(path, samples, *, fonts_dir=None, options=None):
            raise AssertionError("manual 样式不该再量")

        style = {"font": "特黑体", "size_pct": 6.0, "color": "#00FF00"}
        subtitles, _warning = run(tmp_path, monkeypatch, should_not_run, style=style,
                                  style_source={"kind": "manual"},
                                  mode="regenerate")

        assert subtitles["style"] == style

    def test_已经量过的样式不重复量(self, tmp_path, monkeypatch):
        def should_not_run(path, samples, *, fonts_dir=None, options=None):
            raise AssertionError("measured 样式不该再量")

        style = {"font": "特黑体", "size_pct": 4.5, "color": "#FFD400"}
        subtitles, _warning = run(tmp_path, monkeypatch, should_not_run, style=style,
                                  style_source={"kind": "measured"},
                                  mode="regenerate")

        assert subtitles["style"] == style

    def test_重测失败保留老样式并提醒(self, tmp_path, monkeypatch):
        def boom(path, samples, *, fonts_dir=None, options=None):
            raise style_measure.MeasureError("量不了")

        legacy = {"font": "特黑体", "size_pct": 6.0, "color": "#FFD400"}
        subtitles, warning = run(tmp_path, monkeypatch, boom, style=legacy,
                                 mode="regenerate")

        assert subtitles["style"] == legacy
        assert "沿用" in warning

    def test_keep_模式保留文本只补样式(self, tmp_path, monkeypatch):
        measurer = fake_measurer(measurement(
            sample("手动", 30, 60), sample("第二句", 60, 75)))
        subtitles, _warning = run(
            tmp_path, monkeypatch, measurer,
            lines=[{"id": "se_1", "start_frame": 30, "end_frame": 60, "text": "手动"}],
            mode="keep")

        assert subtitles["lines"][0]["text"] == "手动"
        assert subtitles["style"]["color"] == "#FFD400"


@pytest.mark.render
def test_重建接口从文案重建_去重并写逐行样式(tmp_path, monkeypatch):
    """编辑页的重建入口：老工程的重复字幕块会被合并，逐行样式写进时间轴。"""
    from test_api_broll_intervals import (
        app_of, interval, old_broll, post_intervals, saved_timeline, timeline_with,
        write_materials,
    )

    client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))
    library = tmp_path / "library"
    write_materials(library, "普拉提/利益点/m1", "sample_v01")
    cache = tmp_path / "video_scripts.json"
    script = script_with((30, 35, "重复行"), (35, 40, "重复行"),
                         (40, 45, "重复行"), (45, 60, "后面一句"))
    patch_scripts(monkeypatch, cache, script)
    client.app.state.style_measurer = fake_measurer(measurement(
        sample("重复行", 30, 45),
        sample("后面一句", 45, 60, color="#FFFFFF", size=6.7)))

    response = client.post(f"/api/projects/{record.id}/subtitles/rebuild",
                           json={"version": record.version})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["text"] for row in body["lines"]] == ["重复行", "后面一句"]
    saved = saved_timeline(client, record)
    assert saved["subtitles"]["style_source"]["kind"] == "measured"
    assert any(row.get("style_override") for row in saved["subtitles"]["lines"])


@pytest.mark.render
def test_样式重量接口不改文字_只写样式(tmp_path, monkeypatch):
    from test_api_broll_intervals import (
        app_of, old_broll, saved_timeline, timeline_with, write_materials,
    )

    lines = [{"id": "se_1", "start_frame": 30, "end_frame": 45, "text": "手改过的字"},
             {"id": "se_2", "start_frame": 45, "end_frame": 60, "text": "第二句"}]
    client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)], lines=lines))
    library = tmp_path / "library"
    write_materials(library, "sample_v01")
    cache = tmp_path / "video_scripts.json"
    patch_scripts(monkeypatch, cache, script_with((30, 45, "第一句"), (45, 60, "第二句")))
    client.app.state.style_measurer = fake_measurer(measurement(
        sample("第一句", 30, 45), sample("第二句", 45, 60, color="#FFFFFF")))

    response = client.post(f"/api/projects/{record.id}/subtitles/style/measure",
                           json={"version": record.version})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["style"]["color"] == "#FFFFFF"      # 只有「第二句」对上了样本
    assert body["line_styles"]["se_2"]["color"] == "#FFFFFF"
    saved = saved_timeline(client, record)
    assert [row["text"] for row in saved["subtitles"]["lines"]] == ["手改过的字", "第二句"]


def test_重建没有文案时给_422(tmp_path, monkeypatch):
    from test_api_broll_intervals import app_of, old_broll, timeline_with

    client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)]))
    cache = tmp_path / "video_scripts.json"
    monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", cache)

    response = client.post(f"/api/projects/{record.id}/subtitles/rebuild",
                           json={"version": record.version})

    assert response.status_code == 422
    assert "文案" in response.json()["detail"]

class TestKeepDecorations:
    def test_重建文字时保留单行的字幕动画和花字(self, tmp_path, monkeypatch):
        """一键出片会先 keep 再 rebuild；重建文字不能把用户设的动画/花字丢掉。"""
        measurer = fake_measurer(measurement(
            sample("第一句", 30, 45), sample("第二句", 45, 60)))
        old_lines = [
            {"id": "se_1", "text": "第一句", "start_frame": 30, "end_frame": 45,
             "animation": {"preset": "slide_up"}, "huazi": {"style": "gold"}},
        ]

        subtitles, _ = run(tmp_path, monkeypatch, measurer, lines=old_lines)

        row = next(item for item in subtitles["lines"] if item["text"] == "第一句")
        assert row["animation"] == {"preset": "slide_up"}
        assert row["huazi"] == {"style": "gold"}
