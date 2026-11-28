"""上传改两段式：先暂存预识别，人确认了才进素材库。

用户 2026-11-01 定的流程，接口契约按这个钉住：
    选文件（最多 20 条）→ AI 认分类 → 人可以在前端改 → 确认，才真正入库。
确认之前**不能**进 `library/` —— 不然配镜会挑到用户还没要的素材。
"""

import pytest
from fastapi.testclient import TestClient

from server.api.app import create_app
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig
from server.infra.media import LocalLibrary

PROJECT = "普拉提"
CATALOG = {
    "projects": [
        {
            "id": PROJECT,
            "teacher": "示例老师甲",
            "teachers": ["示例老师甲"],
            "keywords": ["普拉提"],
            "categories": {
                "示例老师甲老师动作": {"note": "老师本人演示", "strategy": "老师本人示范"},
                "利益点": {"note": "身材体态变化", "strategy": "对镜展示身材"},
            },
        },
    ]
}


def _config(root) -> AppConfig:
    """测试不调模型：key 留空，AI 那一步会给空建议（真实环境里会填上）。"""
    return AppConfig(projects_dir=root / "projects", library_dir=root / "library",
                     output_dir=root / "output",
                     projects=ProjectCatalog.from_dict(CATALOG), vision_api_key="")


@pytest.fixture
def app_root(tmp_path):
    return tmp_path / "app"


@pytest.fixture
def client(app_root) -> TestClient:
    return TestClient(create_app(_config(app_root)))


def _stage(client: TestClient, clip_factory, name: str = "a.mp4") -> dict:
    path = clip_factory("stage_a")
    with path.open("rb") as handle:
        response = client.post("/api/staging/materials", data={"project": PROJECT},
                               files={"file": (name, handle, "video/mp4")})
    assert response.status_code == 201, response.text
    return response.json()


def test_选文件先进暂存区_素材库里还没有(client, clip_factory, app_root):
    row = _stage(client, clip_factory)

    assert row["staging_id"] and row["thumb_url"].endswith("/thumb")
    assert LocalLibrary.scan(app_root / "library").keys() == [], "确认之前不该进素材库"


def test_确认之后才进素材库_落到人选的分类里(client, clip_factory, app_root):
    row = _stage(client, clip_factory)

    response = client.post("/api/staging/materials/confirm",
                           json={"project": PROJECT, "uploader": "测试",
                                 "items": [{"staging_id": row["staging_id"],
                                            "category": "利益点"}]})

    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["uploaded"]) == 1 and not result["failed"]
    assert result["uploaded"][0]["category"] == "利益点"
    assert result["uploaded"][0]["uploaded_by"] == "测试"
    assert (app_root / "library" / PROJECT / "利益点").is_dir()


def test_没配模型key也能传_分类自己选(client, clip_factory):
    """本地部署的同事不一定有 key：这时 AI 给空建议，但流程不能断。"""
    row = _stage(client, clip_factory)

    assert row["suggested_category"] == ""
    assert "key" in row["suggest_why"]


def test_分类不存在时整批不动_暂存的文件不丢(client, clip_factory):
    row = _stage(client, clip_factory)

    response = client.post("/api/staging/materials/confirm",
                           json={"project": PROJECT,
                                 "items": [{"staging_id": row["staging_id"],
                                            "category": "不存在的分类"}]})

    assert response.status_code == 422
    assert client.get(f"/api/staging/materials?project={PROJECT}").json(), "文件不能丢"


def test_撤掉一条会把暂存的文件删掉(client, clip_factory):
    row = _stage(client, clip_factory)

    assert client.delete(f"/api/staging/materials/{row['staging_id']}").status_code == 200
    assert client.get(f"/api/staging/materials?project={PROJECT}").json() == []


def test_同时待确认最多二十条(client, clip_factory):
    """上限是用户定的（2026-11-22 从 10 调到 20）。真造 20 个视频太慢，直接把暂存索引填满。"""
    for index in range(20):
        client.app.state.staging.create(f"fill{index}.mp4", PROJECT)

    response = client.post("/api/staging/materials", data={"project": PROJECT},
                           files={"file": ("x.mp4", b"not a video", "video/mp4")})

    assert response.status_code == 422
    assert "20" in response.json()["detail"]
