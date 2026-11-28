"""最近方案接口：换标签页/重开浏览器后，手动精修还能拿到空镜方案。

接口本身只是"读磁盘快照 + 翻译成 404"，真正的缓存逻辑在 plan_cache 里，
这里用假实现守住契约（有方案给 plan、没有给 404 人话）。
"""

import pytest
from fastapi.testclient import TestClient

from server.api import routes_plan
from server.api.app import create_app
from server.infra.config import AppConfig


@pytest.fixture
def client(tmp_path) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    return TestClient(create_app(config))


def _project(client) -> dict:
    response = client.post("/api/projects",
                           json={"title": "方案测试", "timeline": {}})
    assert response.status_code == 201
    return response.json()


class TestProjectPlan:
    def test_没配过镜给_404_人话(self, client, monkeypatch):
        project = _project(client)
        monkeypatch.setattr(routes_plan, "merged_last_plan", lambda state, project_id: None)

        response = client.get(f"/api/projects/{project['id']}/plan")

        assert response.status_code == 404
        assert "分析" in response.json()["detail"]

    def test_有方案就返回_job_id_和计划(self, client, monkeypatch):
        project = _project(client)
        plan = {"project": "普拉提", "total_frames": 100, "segments": []}
        monkeypatch.setattr(routes_plan, "merged_last_plan", lambda state, project_id: plan)

        body = client.get(f"/api/projects/{project['id']}/plan").json()

        assert body["job_id"] == "disk"
        assert body["plan"] == plan

    def test_工程不存在给_404(self, client):
        response = client.get("/api/projects/prj_000000000000/plan")

        assert response.status_code == 404
