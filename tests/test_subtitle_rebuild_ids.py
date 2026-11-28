"""P1：显式重建字幕时复用旧 id、区间外手建行不被吞、生成行带 origin/source。

走真实 `/subtitles/rebuild` 接口；样式量测用替身跳过（本用例只关心文字/来源/id）。
"""

from types import SimpleNamespace

import pytest

from server.api import apply_subtitles
from server.domain.timeline import Timeline
from test_api_broll_intervals import (
    app_of,
    old_broll,
    saved_timeline,
    timeline_with,
    write_materials,
)
from test_api_broll_intervals_subtitles import patch_scripts, script_with

MATERIAL = "普拉提/利益点/m1"
DURATION = 300


@pytest.fixture(autouse=True)
def _不量样式(monkeypatch):
    """重建里的量样式要读源片/跑探测，这里用替身跳过（只验文字/来源/id）。"""
    def fake(state, timeline, script, ranges, lines, subtitles, replace_legacy):
        return list(lines), []
    monkeypatch.setattr(apply_subtitles, "_with_measured_style", fake)


def _seed_lines() -> list[dict]:
    return [
        {"id": "sub_manual_1", "start_frame": 30, "end_frame": 45, "text": "第一句",
         "origin": "manual", "animation": {"preset": "fade_in"},
         "huazi": {"style": "gold"}},
        {"id": "sub_manual_2", "start_frame": 45, "end_frame": 60,
         "text": "手改过的字", "origin": "manual"},
        {"id": "sub_manual_9", "start_frame": 200, "end_frame": 230,
         "text": "区间外手建", "origin": "manual"},
        # 旧工程行：没有 origin/source，重建也必须能读
        {"id": "se_7", "start_frame": 60, "end_frame": 90, "text": "旧格式行"},
    ]


def _rebuild(tmp_path, monkeypatch):
    timeline = timeline_with([old_broll(30, 60)], lines=_seed_lines(),
                             duration=DURATION)
    client, record = app_of(tmp_path, timeline)
    library = tmp_path / "library"
    write_materials(library, MATERIAL, "sample_v01")
    patch_scripts(monkeypatch, tmp_path,
                  script_with((30, 45, "第一句"), (45, 60, "第二句")))
    response = client.post(f"/api/projects/{record.id}/subtitles/rebuild",
                           json={"version": record.version})
    assert response.status_code == 200, response.text
    return saved_timeline(client, record)["subtitles"]["lines"]


def test_同文同时间的旧行重建后_id_不变_动画花字还在(tmp_path, monkeypatch):
    lines = _rebuild(tmp_path, monkeypatch)
    by_id = {row["id"]: row for row in lines}

    assert "sub_manual_1" in by_id
    kept = by_id["sub_manual_1"]
    assert kept["text"] == "第一句"
    assert kept["animation"] == {"preset": "fade_in"}
    assert kept["huazi"] == {"style": "gold"}
    assert kept["origin"] == "generated"


def test_生成行带_origin_generated_和_script_source(tmp_path, monkeypatch):
    lines = _rebuild(tmp_path, monkeypatch)
    generated = [row for row in lines if row["text"] in ("第一句", "第二句")]

    for row in generated:
        assert row["origin"] == "generated"
        assert row["source"]["kind"] == "script"
        assert row["source"]["asset_id"] == "sample_v01"
        assert row["source"]["script_version"]


def test_手改文字的行重建后被换掉_但不会伪造旧_id(tmp_path, monkeypatch):
    lines = _rebuild(tmp_path, monkeypatch)
    by_text = {row["text"]: row for row in lines}

    # 文字被用户改过，和源片文案对不上：重建按文案覆盖，且不冒领旧 id
    assert "手改过的字" not in by_text
    assert by_text["第二句"]["id"] != "sub_manual_2"


def test_区间外的手建行和旧格式行都不被吞(tmp_path, monkeypatch):
    lines = _rebuild(tmp_path, monkeypatch)
    by_id = {row["id"]: row for row in lines}

    assert by_id["sub_manual_9"]["text"] == "区间外手建"
    assert by_id["sub_manual_9"]["origin"] == "manual"
    # 旧格式行（没有 origin/source）在区间外，也必须原样保留、不被加字段
    assert by_id["se_7"]["text"] == "旧格式行"
    assert "origin" not in by_id["se_7"]


def test_apply_regenerate_也复用_id_且不吞区间外行(monkeypatch):
    timeline = SimpleNamespace(
        subtitles={"enabled": True, "lines": _seed_lines()},
        is_digital_human=False,
        base={"asset_id": "sample_v01"}, fps=30)
    monkeypatch.setattr(apply_subtitles, "script_of_source",
                        lambda *args, **kwargs: script_with(
                            (30, 45, "第一句"), (45, 60, "第二句")))
    monkeypatch.setattr(apply_subtitles, "script_cache_version", lambda: "9|x|320")

    subtitles, _warning = apply_subtitles.subtitles_for(
        None, timeline, [{"start_frame": 30, "end_frame": 60}], "regenerate", [])

    by_id = {row["id"]: row for row in subtitles["lines"]}
    assert by_id["sub_manual_1"]["animation"] == {"preset": "fade_in"}
    assert by_id["sub_manual_9"]["text"] == "区间外手建"
    assert by_id["sub_manual_1"]["origin"] == "generated"
