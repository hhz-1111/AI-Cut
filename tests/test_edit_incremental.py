"""增量编辑 Step 1 的回归测试：history prune 节流 / manifest 条件写 / 冲突 0 写 / 旧工程兼容。

对应 `docs/INCREMENTAL_EDIT_DESIGN.md` §5 Step 1；三条约束必须一直绿：
乐观锁冲突 0 写盘、history restore 一致、旧工程能读能写。
"""

import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.infra.config import AppConfig
from server.infra.project import history, manifest
from server.infra.project.files import FileProjectRepository


def _timeline(text: str = "第一行", brolls=None, base_asset: str = "asset_a") -> dict:
    return {
        "schema_version": "2.0", "project_id": "", "mode": "rework", "fps": "25",
        "duration_frames": 100, "canvas": {"w": 720, "h": 1280},
        "base": {"asset_id": base_asset, "in_frame": 0, "out_frame": 100},
        "brolls": brolls or [],
        "subtitles": {"enabled": True, "style": {}, "lines": [
            {"id": "l1", "start_frame": 0, "end_frame": 50, "text": text}]},
        "audio_tracks": [], "image_overlays": [], "output": {}, "meta": {},
    }


def _broll(index: int = 0, asset: str = "mat_a") -> dict:
    return {"id": f"b{index}", "start_frame": 10, "end_frame": 40,
            "asset": {"asset_id": asset}}


def _repo(tmp_path: Path) -> FileProjectRepository:
    return FileProjectRepository(tmp_path / "projects")


def _client(tmp_path: Path, repo: FileProjectRepository) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    return TestClient(create_app(config, repository=repo))


def _folder(repo: FileProjectRepository, project_id: str) -> Path:
    return repo.root / project_id


def _fill_history(folder: Path, count: int, start_version: int = 1000) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for offset in range(count):
        version = start_version + offset
        (folder / f"{version:06d}.json").write_text(
            json.dumps({"version": version, "saved_at": "2026-11-13T00:00:00",
                        "timeline": {}}), encoding="utf-8")


def _mark_just_pruned(folder: Path) -> None:
    history._LAST_PRUNE[folder] = time.monotonic()
    history._SINCE_PRUNE[folder] = 0


# ---------- 保存 / history ----------

def test_save_bumps_version_and_history_restore_is_consistent(tmp_path):
    repo = _repo(tmp_path)
    record = repo.create("t", _timeline())
    edited = _timeline("改过的一行")
    saved = repo.save_timeline(record.id, edited, record.version)
    assert saved.version == record.version + 1
    restored = history.load(repo.root, record.id, saved.version)
    assert restored is not None
    assert restored["subtitles"]["lines"][0]["text"] == "改过的一行"
    assert restored["project_id"] == record.id


def test_history_prune_throttled_but_bounded_by_hard_limit(tmp_path):
    repo = _repo(tmp_path)
    record = repo.create("t", _timeline())
    folder = _folder(repo, record.id) / "history"
    _fill_history(folder, 49)          # 加上 create 写的那份 = 50
    _mark_just_pruned(folder)
    counts = []
    timeline = _timeline()
    for _ in range(11):
        repo.save_timeline(record.id, timeline, repo.get(record.id).version)
        counts.append(len(list(folder.glob("*.json"))))
    assert max(counts) <= history.PRUNE_HARD_LIMIT + 1
    assert counts[-1] == history.KEEP_VERSIONS


def test_history_prune_removes_old_versions(tmp_path):
    repo = _repo(tmp_path)
    record = repo.create("t", _timeline())
    folder = _folder(repo, record.id) / "history"
    _fill_history(folder, 10, start_version=2000)
    old = time.time() - 40 * 24 * 3600
    for path in folder.glob("*.json"):
        os.utime(path, (old, old))
    history.reset_throttle()            # 下次保存必定 prune
    repo.save_timeline(record.id, _timeline(), repo.get(record.id).version)
    remaining = [int(path.stem) for path in folder.glob("*.json")]
    assert remaining and all(version < 2000 for version in remaining)


# ---------- manifest 条件写 ----------

def test_manifest_not_rewritten_for_subtitle_edit(tmp_path):
    repo = _repo(tmp_path)
    record = repo.create("t", _timeline(brolls=[_broll()]))
    before = manifest.load(repo.root, record.id)
    before_bytes = (_folder(repo, record.id) / "manifest.json").read_bytes()
    saved = repo.save_timeline(record.id, _timeline("只改字幕", brolls=[_broll()]),
                               record.version)
    after = manifest.load(repo.root, record.id)
    assert saved.version == record.version + 1
    assert after == before                              # 内容和版本号都没动
    assert (_folder(repo, record.id) / "manifest.json").read_bytes() == before_bytes


def test_manifest_rewritten_when_brolls_change(tmp_path):
    repo = _repo(tmp_path)
    record = repo.create("t", _timeline())
    saved = repo.save_timeline(record.id, _timeline(brolls=[_broll()]), record.version)
    after = manifest.load(repo.root, record.id)
    assert after["version"] == saved.version
    assert after["materials"] == [{"asset_id": "mat_a"}]


def test_manifest_rewritten_when_source_changes(tmp_path):
    repo = _repo(tmp_path)
    record = repo.create("t", _timeline(base_asset="asset_a"))
    saved = repo.save_timeline(record.id, _timeline(base_asset="asset_b"), record.version)
    after = manifest.load(repo.root, record.id)
    assert after["version"] == saved.version
    assert after["source"]["asset_id"] == "asset_b"


def test_manifest_kept_current_by_output_and_analysis(tmp_path):
    repo = _repo(tmp_path)
    record = repo.create("t", _timeline())
    repo.set_output(record.id, {"path": "out.mp4", "version": 1,
                                "filename": "out.mp4", "timeline_hash": "h",
                                "render_key": "r", "frames": 100})
    assert manifest.load(repo.root, record.id)["output"]["path"] == "out.mp4"
    manifest.record_analysis(repo.root, record.id, plan_key="p", detection_key="d",
                             files=["cache/a.json"])
    assert manifest.cache_files(manifest.load(repo.root, record.id)) == ["cache/a.json"]


# ---------- 乐观锁 / 旧工程 ----------

def test_conflict_writes_nothing(tmp_path):
    repo = _repo(tmp_path)
    client = _client(tmp_path, repo)
    record = repo.create("t", _timeline())
    folder = _folder(repo, record.id)
    history_before = len(list((folder / "history").glob("*.json")))
    project_before = (folder / "project.json").stat().st_size
    response = client.patch(f"/api/projects/{record.id}/timeline",
                            json={"version": record.version + 5, "timeline": _timeline("x")})
    assert response.status_code == 409
    assert (folder / "project.json").stat().st_size == project_before
    assert len(list((folder / "history").glob("*.json"))) == history_before


def test_old_project_without_manifest_reads_and_saves(tmp_path):
    root = tmp_path / "projects"
    project_id = "prj_00000000abcd"
    folder = root / project_id
    folder.mkdir(parents=True)
    payload = {"id": project_id, "title": "老工程", "version": 3, "status": "draft",
               "output": {}, "timeline": _timeline(), "created_at": "x", "updated_at": "x"}
    (folder / "project.json").write_text(json.dumps(payload, ensure_ascii=False),
                                         encoding="utf-8")
    repo = FileProjectRepository(root)
    record = repo.get(project_id)
    assert record.version == 3
    saved = repo.save_timeline(project_id, _timeline("改"), record.version)
    assert saved.version == 4
    assert manifest.load(root, project_id) is not None  # 保存时补出清单
