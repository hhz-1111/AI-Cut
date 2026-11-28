"""素材库查询接口的契约测试：字段、过滤/排序/分页/分面、画像与上传人 join。

真视频用 ffmpeg 现造（240x320 纯色 1~2 秒）；造不出来就跳过这组用例。
"""

import shutil

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig
from server.infra.material_meta import MaterialMeta
from server.infra.video import reuse
from server.infra.video.materials import content_hash, save_cache

CATALOG = {"projects": [
    {"id": "普拉提", "teacher": "示例老师甲", "teachers": ["示例老师甲"], "categories": {
        "痛点": {"note": "久坐", "short": "痛点"},
        "利益点": {"note": "身材", "short": "利益点"}}},
]}

UPLOADED_AT = "2026-10-18T20:12:00+08:00"
LONG_ID = "普拉提/痛点/久坐"
SHORT_ID = "普拉提/痛点/肩颈"


def _put(source, target) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(source, target)


@pytest.fixture()
def root(tmp_path, clip_factory) -> AppConfig:
    library = tmp_path / "library"
    _put(clip_factory("久坐.mp4", "CC0000", 30), library / "普拉提/痛点/久坐.mp4")
    _put(clip_factory("肩颈.mp4", "0000CC", 60), library / "普拉提/痛点/肩颈.mp4")
    _put(clip_factory("腰.mp4", "00CC00", 30), library / "普拉提/利益点/腰.mp4")
    shutil.copy(library / "普拉提/痛点/久坐.mp4", library / "普拉提/痛点/久坐副本.mp4")
    _seed_cache(tmp_path, library / "普拉提/痛点/久坐.mp4")
    return AppConfig(projects_dir=tmp_path / "projects", library_dir=library,
                     output_dir=tmp_path / "output",
                     projects=ProjectCatalog.from_dict(CATALOG))


def _seed_cache(tmp_path, material) -> None:
    """造一份画像和上传人信息，外加一条跨片使用记录。"""
    digest = content_hash(material)
    save_cache(tmp_path / "materials_profile.json", {digest: {
        "summary": "一名女性坐在沙发上揉腰", "tags": ["久坐", "肩颈"],
        "intents": ["久坐酸痛"],
        "on_screen_text": "", "frames": 30, "fps": "30", "width": 240, "height": 320}})
    MaterialMeta(tmp_path / "materials_meta.json").record(LONG_ID, "小周", UPLOADED_AT)
    reuse.save_history(tmp_path / "reuse_history.json", {"源片A": {digest}})


@pytest.fixture()
def client(root) -> TestClient:
    return TestClient(create_app(root))


def _items(client, **params) -> list[dict]:
    return client.get("/api/library/materials", params=params).json()["items"]


def _by_id(items) -> dict:
    return {item["asset_id"]: item for item in items}


class TestOverview:
    def test_契约形状和统计(self, client):
        body = client.get("/api/library").json()

        assert body["total"] == 4
        assert body["unprofiled"] == 2
        project = body["projects"][0]
        assert project["id"] == "普拉提"
        assert project["teacher"] == "示例老师甲"
        assert project["teachers"] == ["示例老师甲"]
        assert project["total"] == 4
        counts = {item["name"]: item["count"] for item in project["categories"]}
        assert counts == {"痛点": 3, "利益点": 1}
    

class TestItems:
    def test_字段齐全(self, client):
        item = _by_id(_items(client))[LONG_ID]

        expected = {
            "asset_id", "filename", "width", "height", "fps", "frames", "duration_sec",
            "has_audio", "project", "category", "category_short", "is_material",
            "content_hash", "profiled", "used_elsewhere", "summary", "tags", "intents",
            "on_screen_text", "uploaded_by", "uploaded_at", "added_at",
            "used_count"}
        assert expected <= set(item)
        assert (item["width"], item["height"]) == (240, 320)
        assert item["project"] == "普拉提" and item["category_short"] == "痛点"
        assert item["is_material"] is True
        assert item["profiled"] is True
        assert item["summary"] == "一名女性坐在沙发上揉腰"
        assert item["tags"] == ["久坐", "肩颈"]

    def test_上传人和加入时间(self, client):
        item = _by_id(_items(client))[LONG_ID]

        assert item["uploaded_by"] == "小周"
        assert item["uploaded_at"] == UPLOADED_AT
        assert item["added_at"] == UPLOADED_AT

    def test_老素材没有上传人就用文件修改时间(self, client):
        item = _by_id(_items(client))[SHORT_ID]

        assert item["uploaded_by"] == ""
        assert item["uploaded_at"] == ""
        assert item["added_at"]

    def test_画像按内容哈希_join_到每个副本(self, client):
        items = _by_id(_items(client))

        assert items[LONG_ID]["profiled"] is True
        assert items[LONG_ID]["content_hash"] == items["普拉提/痛点/久坐副本"]["content_hash"]
        assert items["普拉提/痛点/久坐副本"]["profiled"] is True

    def test_跨片使用次数和标记(self, client):
        item = _by_id(_items(client))[LONG_ID]

        assert item["used_count"] == 1
        assert item["used_elsewhere"] is True

    def test_exclude_当前源片后不算别片用过(self, client):
        item = _by_id(_items(client, exclude="源片A"))[LONG_ID]

        assert item["used_elsewhere"] is False


class TestFilterThroughApi:
    def test_按分类(self, client):
        assert [item["category"] for item in _items(client, category="利益点")] == ["利益点"]

    def test_搜索词命中文件名(self, client):
        assert [item["filename"] for item in _items(client, q="副")] == ["久坐副本.mp4"]

    def test_搜索词也搜画像摘要(self, client):
        assert len(_items(client, q="沙发")) == 2

    def test_标签走_intents(self, client):
        assert len(_items(client, tag="久坐酸痛")) == 2

    def test_最短帧数(self, client):
        assert [item["filename"] for item in _items(client, min_frames=40)] == ["肩颈.mp4"]

    def test_只要没画像的(self, client):
        assert len(_items(client, profiled=False)) == 2

    def test_只用没被别片用过的(self, client):
        assert len(_items(client, unused=True, exclude="源片A")) == 4
        assert len(_items(client, unused=True)) == 2


class TestSortAndPage:
    def test_按名字升序(self, client):
        names = [item["filename"] for item in _items(client, sort="name")]

        assert names == sorted(names)

    def test_按时长升序(self, client):
        durations = [item["duration_sec"] for item in _items(client, sort="duration")]

        assert durations == sorted(durations)

    def test_按用过次数降序(self, client):
        items = _items(client, sort="used")

        assert items[0]["used_count"] == 1

    def test_推荐排序把没用过的放前面(self, client):
        items = _items(client, sort="recommended")

        assert items[0]["used_count"] == 0

    def test_分页(self, client):
        body = client.get("/api/library/materials",
                          params={"limit": 2, "offset": 3}).json()

        assert body["total"] == 4
        assert len(body["items"]) == 1

    def test_分面忽略搜索词_但统计整个项目(self, client):
        body = client.get("/api/library/materials", params={"q": "副"}).json()

        assert body["total"] == 1
        assert body["facets"]["total"] == 4
        counts = {item["name"]: item["count"] for item in body["facets"]["categories"]}
        assert counts == {"痛点": 3, "利益点": 1}

    def test_分面带上标签(self, client):
        facets = client.get("/api/library/materials").json()["facets"]

        assert {"name": "久坐", "count": 2} in facets["tags"]

    def test_排序值不认识给_422(self, client):
        assert client.get("/api/library/materials", params={"sort": "乱写"}).status_code == 422

    def test_limit_超上限给_422(self, client):
        assert client.get("/api/library/materials",
                          params={"limit": 500}).status_code == 422


class TestOldEndpointsKeepShape:
    def test_旧素材列表字段没少(self, client):
        body = client.get("/api/materials").json()

        assert len(body) == 4
        old_fields = {"asset_id", "filename", "width", "height", "fps", "frames",
                      "duration_sec", "has_audio", "project", "category",
                      "category_short", "is_material", "content_hash", "profiled",
                      "used_elsewhere"}
        assert old_fields <= set(body[0])

    def test_旧源片列表还空着(self, client):
        assert client.get("/api/assets").json() == []

    def test_项目目录形状不变(self, client):
        body = client.get("/api/project-catalog").json()

        assert body[0]["id"] == "普拉提"
        assert {"name", "short"} <= set(body[0]["categories"][0])

    def test_旧接口不写坏工作区(self, client, root):
        client.get("/api/materials")

        assert (root.workspace_dir / "reuse_history.json").is_file()
        assert not (root.workspace_dir / "thumbs").exists()
