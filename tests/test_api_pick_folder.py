"""本机文件夹选择接口：取消、选到、弹不出来三种情况都要能说清楚。"""

import pytest
from fastapi.testclient import TestClient

from server.api import routes_export
from server.api.app import create_app
from server.infra.config import AppConfig
from server.infra.folder_picker import FolderPickerUnavailable


@pytest.fixture
def client(tmp_path) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    return TestClient(create_app(config))


class TestPickFolder:
    def test_选到文件夹返回路径(self, client, monkeypatch):
        monkeypatch.setattr(routes_export, "pick_folder", lambda: r"D:\成片")

        body = client.post("/api/export/pick-folder").json()

        assert body == {"path": r"D:\成片", "cancelled": False}

    def test_取消不报错(self, client, monkeypatch):
        monkeypatch.setattr(routes_export, "pick_folder", lambda: None)

        body = client.post("/api/export/pick-folder").json()

        assert body == {"path": None, "cancelled": True}

    def test_弹不出来给人话_503(self, client, monkeypatch):
        def boom():
            raise FolderPickerUnavailable("打不开文件夹选择框：没有桌面")

        monkeypatch.setattr(routes_export, "pick_folder", boom)

        response = client.post("/api/export/pick-folder")

        assert response.status_code == 503
        assert "手动填绝对路径" in response.json()["detail"]
