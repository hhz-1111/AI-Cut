"""apply-plan + merges 接口契约：合并只写一条 broll、keep 字幕保留、版本正常。"""

from server.api import apply_support, routes_match
from test_api_match_contract import (
    client_and_project,
    make_library,
    plan_of,
    submit_match,
    timeline_with_lines,
)


def test_合并相邻段只写一条_broll_keep_保留字幕(tmp_path, monkeypatch):
    client, record = client_and_project(tmp_path, timeline_with_lines(
        (10, 20, "第一句"), (20, 30, "第二句")))
    make_library(tmp_path, "m1")
    plan = plan_of((10, 20), (20, 30))
    monkeypatch.setattr(routes_match, "run_match",
                        lambda state, pid, progress, project="": plan)
    monkeypatch.setattr(apply_support, "REUSE_HISTORY", tmp_path / "reuse.json")

    job_id = submit_match(client, record.id)
    applied = client.post(f"/api/projects/{record.id}/apply-plan",
                          json={"version": record.version, "job_id": job_id,
                                "subtitles_mode": "keep", "merges": [[0, 1]]})

    assert applied.status_code == 200, applied.text
    assert applied.json()["brolls"] == 1
    saved = client.get(f"/api/projects/{record.id}").json()
    broll = saved["timeline"]["brolls"][0]
    assert (broll["start_frame"], broll["end_frame"]) == (10, 30)
    assert broll["id"] == "br_plan_merged_1"
    assert saved["timeline"]["subtitles"]["enabled"] is True
    assert [row["text"] for row in saved["timeline"]["subtitles"]["lines"]] == ["第一句", "第二句"]
    assert saved["version"] == record.version + 1


def test_合并组不连续给_422(tmp_path, monkeypatch):
    client, record = client_and_project(tmp_path)
    plan = plan_of((10, 20), (20, 30), (30, 40))
    monkeypatch.setattr(routes_match, "run_match",
                        lambda state, pid, progress, project="": plan)
    job_id = submit_match(client, record.id)

    response = client.post(f"/api/projects/{record.id}/apply-plan",
                           json={"version": record.version, "job_id": job_id,
                                 "merges": [[0, 2]]})

    assert response.status_code == 422
    assert "连续的段" in response.json()["detail"]


def test_空_pieces_段跳过_其它段照常写(tmp_path, monkeypatch):
    """P4：一段没配到素材不能拖死整条采纳；跳过它并给带段号/原因的 warning。"""
    client, record = client_and_project(tmp_path, timeline_with_lines((10, 20, "第一句")))
    make_library(tmp_path, "m1")
    plan = {"project": "", "fps": 30.0, "total_frames": 30, "segments": [
        {"start_frame": 10, "end_frame": 20, "pieces": [],
         "note": "这个项目的素材库里没有能用的空镜素材"},
        {"start_frame": 20, "end_frame": 30,
         "pieces": [{"asset_id": "m1", "start_frame": 20, "end_frame": 30,
                     "src_in_frame": 0}]},
    ]}
    monkeypatch.setattr(routes_match, "run_match",
                        lambda state, pid, progress, project="": plan)
    monkeypatch.setattr(apply_support, "REUSE_HISTORY", tmp_path / "reuse.json")
    job_id = submit_match(client, record.id)

    applied = client.post(f"/api/projects/{record.id}/apply-plan",
                          json={"version": record.version, "job_id": job_id})

    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["brolls"] == 1
    assert any("第 1 段" in text and "没配到素材" in text and "原因" in text
               for text in body["warnings"])
    saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
    assert [(row["start_frame"], row["end_frame"]) for row in saved["brolls"]] == [(20, 30)]
