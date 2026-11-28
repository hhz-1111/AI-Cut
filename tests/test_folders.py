"""本机文件夹浏览（导出弹窗自己画的、中文界面）的契约。"""

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.infra.config import AppConfig
from server.infra.folder_browser import FolderBrowseError, list_folder


def test_列子目录_只给文件夹(tmp_path):
    root = tmp_path / "浏览根"
    (root / "拍摄素材").mkdir(parents=True)
    (root / "成片").mkdir()
    (root / "说明.txt").write_text("x", encoding="utf-8")
    (root / "System Volume Information").mkdir()

    got = list_folder(str(root))

    assert {item["name"] for item in got["items"]} == {"拍摄素材", "成片"}
    assert got["path"] == str(root.resolve())
    assert got["parent"] == str(root.resolve().parent)


def test_空路径给盘符和常用位置():
    got = list_folder("")

    assert got["path"] == ""
    assert got["items"] == []
    assert got["roots"], "至少要给出盘符或桌面这类入口"


def test_文件夹不存在给中文错误(tmp_path):
    with pytest.raises(FolderBrowseError) as exc:
        list_folder(str(tmp_path / "根本没有"))

    assert "不存在" in str(exc.value)


def test_接口能列文件夹_也能报错(tmp_path):
    app = create_app(AppConfig(projects_dir=tmp_path / "projects",
                               library_dir=tmp_path / "library",
                               output_dir=tmp_path / "output"))
    client = TestClient(app)
    root = tmp_path / "浏览根"
    (root / "成片目录").mkdir(parents=True)

    ok = client.get("/api/export/folders", params={"path": str(root)})
    assert ok.status_code == 200
    assert [item["name"] for item in ok.json()["items"]] == ["成片目录"]

    bad = client.get("/api/export/folders", params={"path": str(root / "没有")})
    assert bad.status_code == 422
    assert "不存在" in bad.json()["detail"]
