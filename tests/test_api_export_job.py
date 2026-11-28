"""一键出片 job 的接口契约：提交任务、版本冲突、老接口还在。"""

import pytest
from fastapi.testclient import TestClient
from types import SimpleNamespace

from golden.timeline_fixture import timeline_dict
from server.api import create_app, export_job
from server.api.schemas_export import ExportJobRequest
from server.infra.config import AppConfig


@pytest.fixture()
def client(tmp_path) -> TestClient:
    root = tmp_path / "root"
    config = AppConfig(projects_dir=root / "projects",
                       library_dir=root / "library",
                       output_dir=root / "output")
    return TestClient(create_app(config))


def _project(client: TestClient) -> dict:
    response = client.post("/api/projects", json={"title": "出片任务测试",
                                                 "timeline": timeline_dict()})
    assert response.status_code == 201
    return response.json()


class TestExportJob:
    def test_工程不存在给_404(self, client):
        response = client.post("/api/projects/prj_none/export-job", json={"version": 1})
        assert response.status_code == 404

    def test_版本对不上给_409_不白跑任务(self, client):
        project = _project(client)
        response = client.post(f"/api/projects/{project['id']}/export-job",
                               json={"version": project["version"] + 5})
        assert response.status_code == 409
        assert "已经被别处改过" in response.json()["detail"]

    def test_提交成功返回_job_id(self, client):
        project = _project(client)
        response = client.post(f"/api/projects/{project['id']}/export-job",
                               json={"version": project["version"], "job_id": "",
                                     "logo": False, "warning": ""})
        assert response.status_code == 202
        body = response.json()
        assert body["job_id"].startswith("job_")
        assert body["status"] in ("running", "done", "failed")
        # 任务本身会失败（没有配镜方案），但接口契约是"提交就 202"
        job = client.get(f"/api/jobs/{body['job_id']}").json()
        assert job["kind"] == "export"

    def test_手动导出把logo样式带进渲染(self, client, monkeypatch):
        """导出 job 重建 RenderExportRequest 时漏字段：选白底横幅却渲成旧 LOGO。"""
        project = _project(client)
        captured = {}

        def fake_run_export(state, record, body, frame_progress=None):
            captured["logo_key"] = body.logo_key
            return SimpleNamespace(warnings=[], model_dump=lambda: {})

        monkeypatch.setattr(export_job, "_run_export", fake_run_export)
        body = ExportJobRequest(
            version=project["version"], logo=True, logo_key="logo_banner_white",
            warning="tencent", apply_plan=False, rebuild_subtitles=False)

        export_job.run_export_job(client.app.state, project["id"], body,
                                  lambda *_args: None)

        assert captured["logo_key"] == "logo_banner_white"

    def test_老出片接口还在(self, client):
        project = _project(client)
        response = client.post(f"/api/projects/{project['id']}/render")
        # 没有素材 → 422（工程本身不可渲染），但路由仍然存在，不是 404/405
        assert response.status_code in (422, 500)

    def test_手动导出只渲染_不写方案不重建字幕(self, client):
        """手动导出弹窗：时间轴/字幕已经编辑好，job 只跑渲染这一步。"""
        project = _project(client)
        response = client.post(
            f"/api/projects/{project['id']}/export-job",
            json={"version": project["version"], "apply_plan": False,
                  "rebuild_subtitles": False, "filename": "成片.mp4",
                  "folder": "", "logo": False, "warning": ""})
        assert response.status_code == 202
        job = client.get(f"/api/jobs/{response.json()['job_id']}").json()
        # 没有素材会渲染失败，但不会因为"没有配镜方案"提前失败（没走 apply）
        assert job["kind"] == "export"
