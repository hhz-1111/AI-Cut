"""新建分类接口：写配置、建目录、热更新、各种拒绝。"""

import json

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig

PROJECTS = {
    "version": "2",
    "projects": [
        {"id": "普拉提", "teacher": "示例老师甲", "keywords": ["普拉提"],
         "categories": {"痛点": {"note": "久坐", "strategy": "办公久坐痛点",
                                 "short": "痛点"}}},
        {"id": "瑜伽", "teacher": "示例老师乙", "categories": {}},
    ],
}


@pytest.fixture()
def root(tmp_path):
    folder = tmp_path / "root"
    (folder / "config").mkdir(parents=True)
    (folder / "config" / "projects.json").write_text(
        json.dumps(PROJECTS, ensure_ascii=False, indent=2), encoding="utf-8")
    return folder


@pytest.fixture()
def client(root):
    config = AppConfig(projects_dir=root / "projects", library_dir=root / "library",
                       output_dir=root / "output",
                       projects=ProjectCatalog.from_dict(PROJECTS),
                       projects_file=root / "config" / "projects.json")
    return TestClient(create_app(config))


def _create(client, **overrides):
    body = {"project": "普拉提", "name": "产后恢复",
            "note": "产后修复相关画面：素人做恢复动作、居家环境"}
    body.update(overrides)
    return client.post("/api/catalog/categories", json=body)


def _saved(root) -> dict:
    return json.loads((root / "config" / "projects.json").read_text(encoding="utf-8"))


def test_新建分类返回契约形状(client):
    response = _create(client)

    assert response.status_code == 200
    body = response.json()
    assert body["project"] == "普拉提"
    assert body["category"]["name"] == "产后恢复"
    assert body["category"]["note"] == "产后修复相关画面：素人做恢复动作、居家环境"
    # short 字段只留给老调用方，值就是分类名（不再有短名）
    assert body["category"]["short"] == "产后恢复"


def test_写进配置文件_不再写短名(client, root):
    _create(client)

    saved = _saved(root)
    assert saved["version"] == "2"
    assert [item["id"] for item in saved["projects"]] == ["普拉提", "瑜伽"]
    categories = saved["projects"][0]["categories"]
    assert categories["痛点"]["note"] == "久坐"
    assert categories["产后恢复"]["note"] == "产后修复相关画面：素人做恢复动作、居家环境"
    assert "short" not in categories["产后恢复"]


def test_目录会建出来(client, root):
    _create(client)

    assert (root / "library" / "普拉提" / "产后恢复").is_dir()


def test_热更新之后素材库总览就能看到(client):
    _create(client)

    body = client.get("/api/library").json()
    names = [item["name"] for item in body["projects"][0]["categories"]]

    assert "产后恢复" in names


def test_配置重载也能读到(client, root):
    _create(client)

    reloaded = AppConfig.load(root, env={})

    assert reloaded.projects.by_id("普拉提").is_category("产后恢复")


def test_项目不存在给_422(client):
    response = _create(client, project="不存在")

    assert response.status_code == 422
    assert "项目" in response.json()["detail"]


def test_分类重名给_422(client):
    response = _create(client, name="痛点")

    assert response.status_code == 422
    assert "已经有" in response.json()["detail"]


def test_名字带斜杠给_422(client):
    response = _create(client, name="产后/恢复")

    assert response.status_code == 422
    assert "斜杠" in response.json()["detail"]


def test_空名字给_422(client):
    assert _create(client, name="   ").status_code == 422


def test_画面说明为空给_422(client):
    response = _create(client, note="")

    assert response.status_code == 422
    assert "画面细节说明" in response.json()["detail"]


def test_分类名最多十个字(client, root):
    """2026-11-07 用户要求：名字限 10 个字，侧边栏要能完整显示。"""
    ten = "一二三四五六七八九十"
    response = _create(client, name=ten)

    assert response.status_code == 200
    assert _saved(root)["projects"][0]["categories"][ten]["note"]

    response = _create(client, name=ten + "多")
    assert response.status_code == 422
    assert "最多 10 个字" in response.json()["detail"]
