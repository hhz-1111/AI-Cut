"""工程类型（智能换空镜 / 数字人成片）的测试。

盯三件事：新建的工程能标类型、老工程能按时间轴回链自动归位、
列表能按类型分开列 —— 两套工程不能混在同一页里。
"""

import json

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import timeline_dict
from server.api import create_app
from server.domain.project.models import (
    KIND_DIGITAL_HUMAN,
    KIND_REWORK,
    ProjectRecord,
)
from server.infra.config import AppConfig
from server.infra.project import FileProjectRepository

LEGACY_ID = "prj_0123456789ab"


@pytest.fixture
def config(tmp_path) -> AppConfig:
    root = tmp_path / "root"
    return AppConfig(projects_dir=root / "projects",
                     library_dir=root / "library",
                     output_dir=root / "output")


@pytest.fixture
def client(config) -> TestClient:
    return TestClient(create_app(config))


@pytest.fixture
def repo(config) -> FileProjectRepository:
    return FileProjectRepository(config.projects_dir)


def _make(client: TestClient, title: str, kind: str | None = None) -> dict:
    body = {"title": title, "timeline": timeline_dict()}
    if kind is not None:
        body["kind"] = kind
    response = client.post("/api/projects", json=body)
    assert response.status_code == 201
    return response.json()


def _write_legacy(config: AppConfig) -> None:
    """造一个 P2 之前的老工程：没有 kind，只有时间轴里的数字人回链。"""
    data = {
        "id": LEGACY_ID,
        "title": "老数字人工程",
        "version": 1,
        "status": "draft",
        "output": {},
        "timeline": timeline_dict(meta={"digital_task_id": "a" * 32}),
        "created_at": "2026-11-18T00:00:00+00:00",
        "updated_at": "2026-11-18T00:00:00+00:00",
    }
    folder = config.projects_dir / LEGACY_ID
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "project.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8")


class TestRecordKind:
    def test_默认归到智能换空镜(self):
        record = ProjectRecord(id=LEGACY_ID, title="片子", timeline={})

        assert record.resolved_kind == KIND_REWORK

    def test_显式类型优先(self):
        """显式写了 kind 就以它为准，不看时间轴里有没有数字人回链。"""
        record = ProjectRecord(id=LEGACY_ID, title="片子",
                               timeline={"meta": {"digital_task_id": "a" * 32}},
                               kind=KIND_REWORK)

        assert record.resolved_kind == KIND_REWORK

    def test_老工程按时间轴回链归到数字人(self):
        record = ProjectRecord(id=LEGACY_ID, title="片子",
                               timeline={"meta": {"digital_task_id": "a" * 32}})

        assert record.resolved_kind == KIND_DIGITAL_HUMAN

    def test_落盘写的是归位后的类型(self):
        record = ProjectRecord(id=LEGACY_ID, title="片子",
                               timeline={"meta": {"digital_task_id": "a" * 32}})

        assert record.to_dict()["kind"] == KIND_DIGITAL_HUMAN


class TestRepositoryCreate:
    def test_默认类型是智能换空镜(self, repo):
        record = repo.create("测试", timeline_dict())

        assert record.resolved_kind == KIND_REWORK
        saved = json.loads((repo.root / record.id / "project.json")
                           .read_text(encoding="utf-8"))
        assert saved["kind"] == KIND_REWORK

    def test_显式数字人类型落盘(self, repo):
        record = repo.create("数字人成片", timeline_dict(),
                             kind=KIND_DIGITAL_HUMAN)

        assert record.kind == KIND_DIGITAL_HUMAN
        assert repo.get(record.id).resolved_kind == KIND_DIGITAL_HUMAN

    def test_非法类型报中文错(self, repo):
        with pytest.raises(ValueError) as err:
            repo.create("测试", timeline_dict(), kind="乱写的")

        assert "工程类型" in str(err.value)

    def test_列表能按类型过滤(self, repo):
        rework = repo.create("换空镜", timeline_dict())
        digital = repo.create("数字人", timeline_dict(), kind=KIND_DIGITAL_HUMAN)

        assert {record.id for record in repo.list_all()} == {rework.id, digital.id}
        assert [record.id for record in repo.list_all(KIND_REWORK)] == [rework.id]
        assert [record.id for record in repo.list_all(KIND_DIGITAL_HUMAN)] == [digital.id]

    def test_老工程列表按回链归位(self, repo, config):
        _write_legacy(config)

        assert [record.id for record in repo.list_all(KIND_DIGITAL_HUMAN)] == [LEGACY_ID]


class TestApiKind:
    def test_不传类型默认换空镜(self, client):
        assert _make(client, "默认")["kind"] == KIND_REWORK

    def test_可以建数字人工程(self, client):
        assert _make(client, "数字人", kind=KIND_DIGITAL_HUMAN)["kind"] == KIND_DIGITAL_HUMAN

    def test_非法类型被接口挡住(self, client):
        response = client.post("/api/projects",
                               json={"title": "x", "timeline": {}, "kind": "乱写"})

        assert response.status_code == 422

    def test_不传过滤参数还是全部(self, client):
        _make(client, "换空镜")
        _make(client, "数字人", kind=KIND_DIGITAL_HUMAN)

        assert len(client.get("/api/projects").json()) == 2

    def test_按类型过滤列表(self, client):
        rework = _make(client, "换空镜")
        digital = _make(client, "数字人", kind=KIND_DIGITAL_HUMAN)

        rework_rows = client.get("/api/projects", params={"kind": KIND_REWORK}).json()
        digital_rows = client.get("/api/projects",
                                  params={"kind": KIND_DIGITAL_HUMAN}).json()

        assert [row["id"] for row in rework_rows] == [rework["id"]]
        assert [row["id"] for row in digital_rows] == [digital["id"]]

    def test_非法过滤参数给_400_中文(self, client):
        response = client.get("/api/projects", params={"kind": "乱写"})

        assert response.status_code == 400
        assert "工程类型" in response.json()["detail"]

    def test_老工程在数字人列表里(self, client, config):
        _write_legacy(config)

        digital_rows = client.get("/api/projects",
                                  params={"kind": KIND_DIGITAL_HUMAN}).json()

        assert [row["id"] for row in digital_rows] == [LEGACY_ID]
        detail = client.get(f"/api/projects/{LEGACY_ID}").json()
        assert detail["kind"] == KIND_DIGITAL_HUMAN
