"""接口测试。

用 FastAPI 的 TestClient，不用真起服务器 —— 真起服务器的话测试要管端口、
管进程、还要等它起来，慢且脆。

盯的是"接口契约"：状态码对不对、字段全不全、冲突有没有拦住。
仓库本身的行为在 tests/test_project_repository.py 里测，这里不重复。
"""

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import timeline_dict
from server.api import create_app
from server.infra.config import AppConfig


@pytest.fixture
def client(tmp_path) -> TestClient:
    root = tmp_path / "root"
    config = AppConfig(
        projects_dir=root / "projects",
        library_dir=root / "library",
        output_dir=root / "output",
    )
    return TestClient(create_app(config))


def _create(client: TestClient, title: str = "春季女装") -> dict:
    response = client.post("/api/projects", json={"title": title,
                                                 "timeline": timeline_dict()})
    assert response.status_code == 201
    return response.json()


class TestHealth:
    def test_活着(self, client):
        response = client.get("/api/system/health")

        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    def test_带版本号(self, client):
        assert client.get("/api/system/health").json()["version"]


class TestCreate:
    def test_建工程返回_201(self, client):
        response = client.post("/api/projects",
                               json={"title": "测试", "timeline": timeline_dict()})

        assert response.status_code == 201

    def test_返回的字段够用(self, client):
        body = _create(client)

        assert body["id"].startswith("prj_")
        assert body["title"] == "春季女装"
        assert body["version"] == 1
        assert body["status"] == "draft"
        assert body["timeline"]["duration_frames"] == 600

    def test_不传标题有默认名(self, client):
        response = client.post("/api/projects", json={"timeline": timeline_dict()})

        assert response.json()["title"] == "未命名工程"

    def test_标题太长被接口挡住(self, client):
        """校验在接口这一层做，别让它流到业务里去。"""
        response = client.post("/api/projects",
                               json={"title": "啊" * 100, "timeline": {}})

        assert response.status_code == 422

    def test_时间轴会被对齐到工程号(self, client):
        body = _create(client)

        assert body["timeline"]["project_id"] == body["id"]


class TestList:
    def test_空的时候是空列表(self, client):
        assert client.get("/api/projects").json() == []

    def test_列出刚建的(self, client):
        created = _create(client)

        listed = client.get("/api/projects").json()

        assert [item["id"] for item in listed] == [created["id"]]

    def test_列表不带时间轴(self, client):
        """列表里塞全量时间轴，包会大得没法看。"""
        _create(client)

        assert "timeline" not in client.get("/api/projects").json()[0]


class TestGet:
    def test_读单个工程(self, client):
        created = _create(client)

        body = client.get(f"/api/projects/{created['id']}").json()

        assert body["id"] == created["id"]
        assert body["timeline"]["duration_frames"] == 600
        # 时间轴内容指纹（成片复用按它比较）
        assert len(body["timeline_hash"]) == 64

    def test_不存在给_404_并且说人话(self, client):
        response = client.get("/api/projects/prj_000000000000")

        assert response.status_code == 404
        assert "不存在" in response.json()["detail"]

    def test_id_乱写不会读别人文件(self, client):
        response = client.get("/api/projects/..%2F..%2Fetc%2Fpasswd")

        assert response.status_code == 404


class TestSaveTimeline:
    def test_存一次版本加一(self, client):
        created = _create(client)
        changed = timeline_dict(duration_frames=1200)

        response = client.patch(f"/api/projects/{created['id']}/timeline",
                                json={"version": 1, "timeline": changed})

        assert response.status_code == 200
        assert response.json()["version"] == 2

    def test_改动真的存下去了(self, client):
        created = _create(client)
        client.patch(f"/api/projects/{created['id']}/timeline",
                     json={"version": 1, "timeline": timeline_dict(duration_frames=1200)})

        body = client.get(f"/api/projects/{created['id']}").json()

        assert body["timeline"]["duration_frames"] == 1200

    def test_版本对不上给_409_带服务端版本(self, client):
        """两个人同时改，后保存的必须被拦住 —— 前端要拿这个提示用户。"""
        created = _create(client)
        client.patch(f"/api/projects/{created['id']}/timeline",
                     json={"version": 1, "timeline": timeline_dict()})

        response = client.patch(f"/api/projects/{created['id']}/timeline",
                                json={"version": 1, "timeline": timeline_dict()})

        assert response.status_code == 409
        assert response.json()["detail"]["server_version"] == 2

    def test_冲突之后内容没被改坏(self, client):
        created = _create(client)
        client.patch(f"/api/projects/{created['id']}/timeline",
                     json={"version": 1, "timeline": timeline_dict(duration_frames=1200)})

        client.patch(f"/api/projects/{created['id']}/timeline",
                     json={"version": 1, "timeline": timeline_dict(duration_frames=999)})

        body = client.get(f"/api/projects/{created['id']}").json()
        assert body["timeline"]["duration_frames"] == 1200

    def test_版本号必须是正数(self, client):
        created = _create(client)

        response = client.patch(f"/api/projects/{created['id']}/timeline",
                                json={"version": 0, "timeline": {}})

        assert response.status_code == 422

    def test_存不存在的工程给_404(self, client):
        response = client.patch("/api/projects/prj_000000000000/timeline",
                                json={"version": 1, "timeline": {}})

        assert response.status_code == 404


class TestDelete:
    def test_删掉返回_204(self, client):
        created = _create(client)

        assert client.delete(f"/api/projects/{created['id']}").status_code == 204
        assert client.get(f"/api/projects/{created['id']}").status_code == 404

    def test_删不存在给_404(self, client):
        assert client.delete("/api/projects/prj_000000000000").status_code == 404


class TestRename:
    def test_改名成功_版本不变(self, client):
        created = _create(client)

        response = client.patch(f"/api/projects/{created['id']}/title",
                                json={"title": "改过的名字"})

        assert response.status_code == 200
        assert response.json()["title"] == "改过的名字"
        assert response.json()["version"] == created["version"]
        assert client.get(f"/api/projects/{created['id']}").json()["title"] == "改过的名字"

    def test_只有空格的名字被挡住(self, client):
        created = _create(client)

        response = client.patch(f"/api/projects/{created['id']}/title",
                                json={"title": "   "})

        assert response.status_code == 400
        assert "不能为空" in response.json()["detail"]

    def test_空串和超长被接口校验挡住(self, client):
        created = _create(client)

        assert client.patch(f"/api/projects/{created['id']}/title",
                            json={"title": ""}).status_code == 422
        assert client.patch(f"/api/projects/{created['id']}/title",
                            json={"title": "啊" * 100}).status_code == 422

    def test_改名不会改时间轴内容指纹(self, client):
        created = _create(client)
        before = client.get(f"/api/projects/{created['id']}").json()["timeline_hash"]

        client.patch(f"/api/projects/{created['id']}/title", json={"title": "新名字"})

        assert client.get(f"/api/projects/{created['id']}").json()["timeline_hash"] == before

    def test_改不存在的工程给_404(self, client):
        response = client.patch("/api/projects/prj_000000000000/title",
                                json={"title": "新名字"})

        assert response.status_code == 404


class TestStartup:
    def test_启动会把目录建出来(self, tmp_path):
        root = tmp_path / "root"
        config = AppConfig(projects_dir=root / "projects",
                           library_dir=root / "library",
                           output_dir=root / "output")

        create_app(config)

        assert config.projects_dir.is_dir()
        assert config.library_dir.is_dir()
        assert config.output_dir.is_dir()
