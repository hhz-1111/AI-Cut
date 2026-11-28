"""草稿文件夹 + manifest + 缓存引用回收（2026-11-07 方案 C）。"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import timeline_dict
from server.api import create_app
from server.infra.config import AppConfig
from server.infra.project import cache_gc, manifest
from server.infra.project.files import FileProjectRepository
from server.infra.project.layout import (
    history_dir,
    migrate_layout,
    output_dir,
)


def timeline() -> dict:
    return timeline_dict()


def make_app(tmp_path) -> tuple[TestClient, AppConfig]:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    return TestClient(create_app(config)), config


class TestDraftFolder:
    def test_一个工程一个文件夹_本体清单历史都在里面(self, tmp_path):
        repo = FileProjectRepository(tmp_path / "projects")
        record = repo.create("片子", timeline())
        repo.save_timeline(record.id, timeline(), record.version)

        draft = tmp_path / "projects" / record.id
        assert (draft / "project.json").is_file()
        assert (draft / "manifest.json").is_file()
        assert (history_dir(tmp_path / "projects", record.id) / "000002.json").is_file()

    def test_老布局启动时自动搬进草稿文件夹(self, tmp_path):
        root = tmp_path / "projects"
        project = root / "prj_000000000001"
        project.mkdir(parents=True)
        (project / "project.json").write_text("{}", encoding="utf-8")
        (tmp_path / "history" / "prj_000000000001").mkdir(parents=True)
        (tmp_path / "history" / "prj_000000000001" / "000001.json").write_text(
            "{}", encoding="utf-8")
        (tmp_path / "output" / "prj_000000000001").mkdir(parents=True)
        (tmp_path / "output" / "prj_000000000001" / "output.mp4").write_bytes(b"old")

        migrated = migrate_layout(root, tmp_path / "output")

        assert migrated == ["prj_000000000001"]
        assert (project / "history" / "000001.json").is_file()
        assert (project / "output" / "output.mp4").read_bytes() == b"old"
        # 再跑一次是空操作，不会把已经搬进去的东西挪走
        assert migrate_layout(root, tmp_path / "output") == []
        assert (project / "output" / "output.mp4").is_file()

    def test_老工程没有清单时启动补一份(self, tmp_path):
        root = tmp_path / "projects"
        project = root / "prj_000000000002"
        project.mkdir(parents=True)
        record = {
            "id": project.name, "title": "老片子", "version": 3, "status": "draft",
            "timeline": {"base": {"asset_id": "上传/老片子.mp4"}, "brolls": []},
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
        (project / "project.json").write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8")

        created = manifest.ensure_all(root)

        assert created == ["prj_000000000002"]
        data = manifest.load(root, "prj_000000000002")
        assert data["title"] == "老片子"
        assert data["source"]["asset_id"] == "上传/老片子.mp4"
        assert data["timeline_hash"]


class TestManifest:
    def test_清单记源片素材和成片(self, tmp_path):
        repo = FileProjectRepository(tmp_path / "projects")
        data = timeline()
        data["base"] = {"asset_id": "上传/源片.mp4"}
        data["brolls"] = [{"id": "br1", "asset": {"asset_id": "普拉提/痛点/a.mp4"}},
                          {"id": "br2", "asset": {"asset_id": "普拉提/痛点/b.mp4"}}]
        record = repo.create("片子", data)
        repo.set_output(record.id, {"path": "output.mp4", "version": 1,
                                    "timeline_hash": "h", "render_key": "rev=r9;"})

        saved = manifest.load(tmp_path / "projects", record.id)

        assert saved["source"]["asset_id"] == "上传/源片.mp4"
        assert [item["asset_id"] for item in saved["materials"]] == [
            "普拉提/痛点/a.mp4", "普拉提/痛点/b.mp4"]
        assert saved["output"]["render_key"] == "rev=r9;"
        assert saved["timeline_hash"]

    def test_记分析缓存引用(self, tmp_path):
        repo = FileProjectRepository(tmp_path / "projects")
        record = repo.create("片子", timeline())

        manifest.record_analysis(tmp_path / "projects", record.id,
                                 plan_key="abc", detection_key="det",
                                 files=["plan_cache/abc.json",
                                        "detection_cache/det.json"],
                                 source_hash="sha-source")

        saved = manifest.load(tmp_path / "projects", record.id)
        assert saved["caches"]["plan_key"] == "abc"
        assert saved["caches"]["files"] == ["detection_cache/det.json",
                                            "plan_cache/abc.json"]
        assert saved["source"]["content_hash"] == "sha-source"

    def test_汇总所有工程引用(self, tmp_path):
        repo = FileProjectRepository(tmp_path / "projects")
        first = repo.create("一", timeline())
        second = repo.create("二", timeline())
        manifest.record_analysis(tmp_path / "projects", first.id, plan_key="k1",
                                 files=["plan_cache/k1.json"])
        manifest.record_analysis(tmp_path / "projects", second.id, plan_key="k2",
                                 files=["plan_cache/k2.json", "plan_cache/k1.json"])

        assert manifest.referenced_files(tmp_path / "projects") == {
            "plan_cache/k1.json", "plan_cache/k2.json"}

    def test_工程在分析途中被删_不再给它造草稿(self, tmp_path):
        """分析跑几分钟，用户中途删了工程：收尾不能再凭空造一个只有 manifest 的目录。"""
        repo = FileProjectRepository(tmp_path / "projects")
        record = repo.create("临时", timeline())
        repo.delete(record.id)

        manifest.record_analysis(tmp_path / "projects", record.id, plan_key="k",
                                 files=["plan_cache/k.json"])

        assert not (tmp_path / "projects" / record.id).exists()


class TestCacheGc:
    def _cache_file(self, workspace: Path, rel: str) -> Path:
        target = workspace / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{}", encoding="utf-8")
        return target

    def test_删工程只清它独占的缓存_共用的保留(self, tmp_path):
        workspace = tmp_path
        projects = workspace / "projects"
        repo = FileProjectRepository(projects)
        keep = repo.create("留着", timeline())
        drop = repo.create("删掉", timeline())
        shared = self._cache_file(workspace, "plan_cache/shared.json")
        unique = self._cache_file(workspace, "plan_cache/unique.json")
        manifest.record_analysis(projects, keep.id, plan_key="shared",
                                 files=["plan_cache/shared.json"])
        manifest.record_analysis(projects, drop.id, plan_key="unique",
                                 files=["plan_cache/shared.json",
                                        "plan_cache/unique.json"])
        deleted_manifest = manifest.load(projects, drop.id)
        repo.delete(drop.id)

        removed = cache_gc.prune_deleted(workspace, projects, deleted_manifest)

        assert removed == ["plan_cache/unique.json"]
        assert not unique.exists()
        assert shared.exists()

    def test_按年龄回收_有人用的和新的不删(self, tmp_path):
        workspace = tmp_path
        projects = workspace / "projects"
        repo = FileProjectRepository(projects)
        record = repo.create("片子", timeline())
        used = self._cache_file(workspace, "plan_cache/used.json")
        old = self._cache_file(workspace, "detection_cache/old.json")
        fresh = self._cache_file(workspace, "detection_cache/fresh.json")
        manifest.record_analysis(projects, record.id, plan_key="used",
                                 files=["plan_cache/used.json"])
        stale = 60 * 24 * 3600
        import os
        for path in (used, old):
            os.utime(path, (path.stat().st_atime, path.stat().st_mtime - stale))

        found = cache_gc.collect_old(workspace, projects, max_age_days=30, apply=True)

        assert found == ["detection_cache/old.json"]
        assert used.exists() and fresh.exists() and not old.exists()

    def test_删工程接口会清草稿和引用缓存(self, tmp_path):
        client, config = make_app(tmp_path)
        created = client.post("/api/projects",
                              json={"title": "临时", "timeline": timeline()}).json()
        project_id = created["id"]
        workspace = tmp_path
        cache_target = workspace / "plan_cache" / "solo.json"
        cache_target.parent.mkdir(parents=True, exist_ok=True)
        cache_target.write_text("{}", encoding="utf-8")
        manifest.record_analysis(config.projects_dir, project_id, plan_key="solo",
                                 files=["plan_cache/solo.json"])
        last_plan = workspace / "last_plans" / "x.json"
        last_plan.parent.mkdir(parents=True, exist_ok=True)
        last_plan.write_text("{}", encoding="utf-8")
        from server.infra.video.plan_cache import _project_key
        last_plan.rename(workspace / "last_plans" / f"{_project_key(project_id)}.json")

        response = client.delete(f"/api/projects/{project_id}")

        assert response.status_code == 204
        assert not (config.projects_dir / project_id).exists()
        assert not cache_target.exists()
        assert not (workspace / "last_plans" / f"{_project_key(project_id)}.json").exists()
