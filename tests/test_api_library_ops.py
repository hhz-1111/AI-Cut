"""删分类 / 移动素材的接口契约。

用**工作区里的现成视频**当素材：这台机器造不出测试视频（nvenc 在 240×320 上报错，
clip_factory 全跳过），但素材库里就有真片段。找不到就跳过，不依赖用户数据。
"""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.api.app import create_app
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig
from server.infra.media import LocalLibrary

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "workspace" / "library" / "上传"
PROJECT = "普拉提"
CATALOG = {
    "projects": [{
        "id": PROJECT, "teacher": "示例老师甲", "teachers": ["示例老师甲"],
        "teacher_categories": ["老师动作"],
        "categories": {"老师动作": {"strategy": "老师本人示范", "short": "老师动作"},
                       "利益点": {"strategy": "对镜展示身材", "short": "利益点"}},
    }]
}


@pytest.fixture
def video() -> Path:
    found = sorted(SAMPLE_DIR.glob("*.mp4")) if SAMPLE_DIR.is_dir() else []
    if not found:
        pytest.skip("工作区里没有现成测试视频")
    return found[0]


@pytest.fixture
def env(tmp_path, video):
    """临时素材库：两个分类各放一条真视频。"""
    root = tmp_path / "app"
    library = root / "library"
    for category in ("利益点", "老师动作"):
        folder = library / PROJECT / category
        folder.mkdir(parents=True)
        shutil.copyfile(video, folder / f"{category}.mp4")
    projects_file = root / "config" / "projects.json"
    projects_file.parent.mkdir(parents=True)
    projects_file.write_text(json.dumps(CATALOG, ensure_ascii=False), encoding="utf-8")

    config = AppConfig(projects_dir=root / "projects", library_dir=library,
                       output_dir=root / "output", projects_file=projects_file,
                       projects=ProjectCatalog.from_dict(CATALOG), vision_api_key="")
    client = TestClient(create_app(config))
    return client, library, projects_file


def _ids(library: Path, category: str) -> list[str]:
    return [entry.asset_id for entry in LocalLibrary.scan(library).entries()
            if entry.category == category]


def test_移动素材_换分类并且保留上传人(env):
    client, library, _ = env
    asset_id = _ids(library, "利益点")[0]
    client.app.state.material_meta.record(asset_id, "小周")

    response = client.post("/api/materials/move", json={
        "asset_ids": [asset_id], "project": PROJECT, "category": "老师动作"})

    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["moved"]) == 1 and not result["failed"]
    moved = result["moved"][0]
    assert moved["category"] == "老师动作"
    assert moved["uploaded_by"] == "小周", "上传人不能因为挪目录丢了"
    assert not (library / PROJECT / "利益点" / "利益点.mp4").is_file()
    assert (library / PROJECT / "老师动作" / "利益点.mp4").is_file()


def test_移动素材_分类不存在就整批不动(env):
    client, library, _ = env
    asset_id = _ids(library, "利益点")[0]

    response = client.post("/api/materials/move", json={
        "asset_ids": [asset_id], "project": PROJECT, "category": "没有这个分类"})

    assert response.status_code == 422
    assert (library / PROJECT / "利益点" / "利益点.mp4").is_file()


def test_移动素材_已经在目标分类里会说清楚(env):
    client, library, _ = env
    asset_id = _ids(library, "利益点")[0]

    result = client.post("/api/materials/move", json={
        "asset_ids": [asset_id], "project": PROJECT, "category": "利益点"}).json()

    assert not result["moved"]
    assert "已经在这个分类" in result["failed"][0]["reason"]


def test_删分类_素材进回收站_分类从配置消失(env):
    client, library, projects_file = env

    response = client.delete(f"/api/catalog/categories?project={PROJECT}&name=利益点")

    assert response.status_code == 200, response.text
    assert response.json()["trashed"] == 1
    assert len(client.get("/api/library/trash").json()["items"]) == 1
    assert not (library / PROJECT / "利益点").is_dir(), "空目录也要清掉"
    saved = json.loads(projects_file.read_text(encoding="utf-8"))
    assert "利益点" not in saved["projects"][0]["categories"]
    assert "利益点" not in saved["projects"][0]["teacher_categories"]


def test_删分类_配置写不进去要把素材放回去(env):
    """先挪回收站、后写配置 —— 写失败必须回滚，不然素材凭空少了（真踩过）。"""
    client, library, projects_file = env
    projects_file.unlink()

    response = client.delete(f"/api/catalog/categories?project={PROJECT}&name=利益点")

    assert response.status_code == 422
    assert (library / PROJECT / "利益点" / "利益点.mp4").is_file(), "素材必须放回原位"
    assert client.get("/api/library/trash").json()["items"] == []
