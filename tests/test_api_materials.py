"""上传 / 删除（回收站）/ 恢复接口的契约测试。"""

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig

CATALOG = {"projects": [
    {"id": "普拉提", "teacher": "示例老师甲", "categories": {
        "痛点": {"note": "久坐", "strategy": "办公久坐痛点", "short": "痛点"}}},
]}

CLIP_NAME = "久坐.mp4"


@pytest.fixture()
def app(tmp_path):
    return create_app(AppConfig(
        projects_dir=tmp_path / "projects", library_dir=tmp_path / "library",
        output_dir=tmp_path / "output", projects=ProjectCatalog.from_dict(CATALOG)))


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def clip(clip_factory) -> bytes:
    return clip_factory(CLIP_NAME, "CC0000", 30).read_bytes()


def _upload(client, clip: bytes, name: str = CLIP_NAME, project: str = "普拉提",
            category: str = "痛点", uploader: str = "小周"):
    return client.post("/api/materials/upload",
                       data={"project": project, "category": category,
                             "uploader": uploader},
                       files={"file": (name, clip, "video/mp4")})


class TestUpload:
    def test_返回_MaterialItem_超集(self, app, client, clip):
        response = _upload(client, clip)

        assert response.status_code == 201
        body = response.json()
        old_fields = {"asset_id", "filename", "width", "height", "fps", "frames",
                      "duration_sec", "has_audio", "project", "category",
                      "category_short", "is_material", "content_hash", "profiled",
                      "used_elsewhere"}
        assert old_fields <= set(body)
        assert body["asset_id"] == "普拉提/痛点/久坐"
        assert body["filename"] == CLIP_NAME
        assert body["is_material"] is True
        assert body["profiled"] is False
        assert body["uploaded_by"] == "小周"
        assert body["uploaded_at"]
        assert body["duplicate_of"] == ""
        assert (app.state.config.library_dir / "普拉提/痛点" / CLIP_NAME).is_file()

    def test_同名自动加编号(self, client, clip):
        _upload(client, clip)

        body = _upload(client, clip).json()

        assert body["filename"] == "久坐 (2).mp4"
        assert body["asset_id"] == "普拉提/痛点/久坐 (2)"

    def test_同内容给_duplicate_of_但仍然成功(self, client, clip):
        first = _upload(client, clip).json()

        body = _upload(client, clip, name="另一条.mp4").json()

        assert body["duplicate_of"] == first["asset_id"]
        assert body["asset_id"] != first["asset_id"]

    def test_项目没登记给_422(self, client, clip):
        response = _upload(client, clip, project="不存在")

        assert response.status_code == 422
        assert "项目" in response.json()["detail"]

    def test_分类没登记给_422(self, client, clip):
        response = _upload(client, clip, category="野分类")

        assert response.status_code == 422
        assert "分类" in response.json()["detail"]

    def test_不是视频给_422_并且不留垃圾文件(self, client, app):
        response = _upload(client, b"not a video", name="假的.mp4")

        assert response.status_code == 422
        folder = app.state.config.library_dir / "普拉提" / "痛点"
        assert list(folder.glob("*")) == []


class TestTrash:
    def test_删除是移进回收站不是硬删(self, client, app, clip):
        asset_id = _upload(client, clip).json()["asset_id"]
        source = app.state.config.library_dir / "普拉提/痛点" / CLIP_NAME

        response = client.delete("/api/materials/" + asset_id)

        assert response.status_code == 200
        assert response.json() == {"trashed": asset_id}
        assert not source.exists()
        trashed = list((app.state.config.workspace_dir / "trash").glob("tr_*/普拉提/痛点/久坐.mp4"))
        assert len(trashed) == 1

    def test_回收站列表字段齐全(self, client, clip):
        asset_id = _upload(client, clip).json()["asset_id"]
        client.delete("/api/materials/" + asset_id)

        body = client.get("/api/library/trash").json()

        assert len(body["items"]) == 1
        item = body["items"][0]
        assert item["asset_id"] == asset_id
        assert item["filename"] == CLIP_NAME
        assert item["project"] == "普拉提" and item["category"] == "痛点"
        assert item["uploaded_by"] == "小周"
        assert item["trash_id"].startswith("tr_")
        assert item["trashed_at"]

    def test_恢复回原相对路径(self, client, app, clip):
        asset_id = _upload(client, clip).json()["asset_id"]
        client.delete("/api/materials/" + asset_id)
        trash_id = client.get("/api/library/trash").json()["items"][0]["trash_id"]

        response = client.post(f"/api/library/trash/{trash_id}/restore")

        assert response.status_code == 200
        assert response.json() == {"restored": asset_id}
        assert (app.state.config.library_dir / "普拉提/痛点" / CLIP_NAME).is_file()
        assert client.get("/api/library/trash").json()["items"] == []

    def test_恢复时原位置被占用就加编号(self, client, app, clip):
        asset_id = _upload(client, clip).json()["asset_id"]
        client.delete("/api/materials/" + asset_id)
        trash_id = client.get("/api/library/trash").json()["items"][0]["trash_id"]
        # 腾出来的位置被另一条同名素材占了
        (app.state.config.library_dir / "普拉提/痛点" / CLIP_NAME).write_bytes(b"fake")

        body = client.post(f"/api/library/trash/{trash_id}/restore").json()

        assert body["restored"] == "普拉提/痛点/久坐 (2)"
        assert (app.state.config.library_dir / "普拉提/痛点/久坐 (2).mp4").is_file()

    def test_恢复不存在的给_404(self, client):
        response = client.post("/api/library/trash/tr_none/restore")

        assert response.status_code == 404
        assert "回收站" in response.json()["detail"]

    def test_删不存在的给_404(self, client):
        assert client.delete("/api/materials/普拉提/痛点/没有").status_code == 404

    def test_源片不能当素材删(self, client, app):
        source = app.state.config.library_dir / "普拉提/源片/原片.mp4"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"fake")

        response = client.delete("/api/materials/普拉提/源片/原片")

        assert response.status_code == 422
        assert source.is_file()
