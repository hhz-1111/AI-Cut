"""素材 meta 接口：重选时段弹窗查单条素材的总帧/帧率。

`GET /api/library/materials/meta?asset_id=...` 返回和素材库列表同一形状的 MaterialItem
（不扫全库：走库扫描缓存 + 媒体索引）；找不到给 404 人话。
"""

import shutil

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig

CATALOG = {"projects": [
    {"id": "普拉提", "teacher": "示例老师甲", "categories": {
        "痛点": {"short": "痛点"}}},
]}
MATERIAL = "普拉提/痛点/久坐"


@pytest.fixture()
def client(tmp_path, clip_factory) -> TestClient:
    library = tmp_path / "library"
    target = library / f"{MATERIAL}.mp4"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(clip_factory("久坐.mp4", "CC0000", 30), target)
    config = AppConfig(projects_dir=tmp_path / "projects", library_dir=library,
                       output_dir=tmp_path / "output",
                       projects=ProjectCatalog.from_dict(CATALOG))
    return TestClient(create_app(config))


def test_返回单条素材元数据(client):
    response = client.get("/api/library/materials/meta",
                          params={"asset_id": MATERIAL})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["asset_id"] == MATERIAL
    assert body["filename"] == "久坐.mp4"
    assert body["is_material"] is True
    assert body["frames"] > 0
    assert body["duration_sec"] > 0
    assert body["fps"]
    assert "content_hash" in body


def test_找不到素材给_404_人话(client):
    response = client.get("/api/library/materials/meta",
                          params={"asset_id": "普拉提/痛点/没有这条"})

    assert response.status_code == 404
    assert "找不到" in response.json()["detail"]
