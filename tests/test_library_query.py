"""素材库过滤/排序/分面的纯逻辑测试：不碰文件、不跑 ffprobe。"""

from server.domain.video.library import MaterialQuery, overview_of, page_of
from server.domain.video.project import ProjectCatalog

CATALOG = ProjectCatalog.from_dict({"projects": [
    {"id": "普拉提", "teacher": "示例老师甲", "categories": {
        "痛点": {"short": "痛点", "strategy": "办公久坐痛点"},
        "利益点": {"short": "利益点", "strategy": "对镜展示身材"}}},
    {"id": "瑜伽", "teacher": "示例老师乙", "categories": {"痛点": {"short": "痛点"}}},
]})


def row(asset_id: str = "普拉提/痛点/a", **overrides) -> dict:
    data = {
        "asset_id": asset_id,
        "filename": asset_id.rsplit("/", 1)[-1] + ".mp4",
        "width": 1080, "height": 1920, "fps": "30", "frames": 30,
        "duration_sec": 1.0, "has_audio": False,
        "project": asset_id.split("/")[0], "category": asset_id.split("/")[1],
        "category_short": asset_id.split("/")[1], "is_material": True,
        "content_hash": "hash_" + asset_id, "profiled": True, "used_elsewhere": False,
        "summary": "", "tags": [], "intents": [], "strategy": "", "on_screen_text": "",
        "uploaded_by": "", "uploaded_at": "", "added_at": "2026-10-18T20:00:00+08:00",
        "used_count": 0,
    }
    data.update(overrides)
    return data


ROWS = [
    row("普拉提/痛点/久坐", filename="久坐.mp4", frames=30, duration_sec=1.0,
        added_at="2026-10-18T20:00:00+08:00", used_count=2,
        summary="女生坐在沙发上揉腰", tags=["久坐", "沙发"], intents=["久坐酸痛"],
        strategy="痛点", profiled=True, used_elsewhere=True,
        uploaded_by="小周"),
    row("普拉提/痛点/肩颈", filename="肩颈.mp4", frames=60, duration_sec=2.0,
        added_at="2026-10-18T21:00:00+08:00", strategy="痛点",
        profiled=False),
    row("普拉提/利益点/镜子", filename="Shoulder.MP4", frames=45, duration_sec=1.5,
        added_at="2026-10-18T19:00:00+08:00", strategy="利益点",
        tags=["对镜"], intents=["身材变化"], on_screen_text="限时特价",
        profiled=False),
]


class TestFilter:
    def test_按项目过滤(self):
        assert len(page_of(ROWS, MaterialQuery(project="普拉提"))["items"]) == 3
        assert page_of(ROWS, MaterialQuery(project="瑜伽"))["items"] == []

    def test_按分类过滤(self):
        items = page_of(ROWS, MaterialQuery(category="利益点"))["items"]

        assert [item["asset_id"] for item in items] == ["普拉提/利益点/镜子"]

    def test_搜索词命中文件名和摘要并忽略大小写(self):
        assert page_of(ROWS, MaterialQuery(q="shoulder"))["total"] == 1
        assert page_of(ROWS, MaterialQuery(q="沙发"))["total"] == 1
        assert page_of(ROWS, MaterialQuery(q="特价"))["total"] == 1

    def test_标签同时命中_tags_和_intents(self):
        assert page_of(ROWS, MaterialQuery(tag="久坐"))["total"] == 1
        assert page_of(ROWS, MaterialQuery(tag="久坐酸痛"))["total"] == 1

    def test_最短帧数过滤(self):
        assert page_of(ROWS, MaterialQuery(min_frames=40))["total"] == 2

    def test_没画像的过滤(self):
        assert page_of(ROWS, MaterialQuery(profiled=True))["total"] == 1
        assert page_of(ROWS, MaterialQuery(profiled=False))["total"] == 2

    def test_只用没被别片用过的(self):
        assert page_of(ROWS, MaterialQuery(unused=True))["total"] == 2

    def test_按上传人过滤(self):
        items = page_of(ROWS, MaterialQuery(uploader="小周"))["items"]

        assert [item["filename"] for item in items] == ["久坐.mp4"]
        assert page_of(ROWS, MaterialQuery(uploader="别人"))["total"] == 0


class TestSort:
    def test_默认按加入时间倒序(self):
        items = page_of(ROWS, MaterialQuery())["items"]

        assert [item["asset_id"] for item in items] == [
            "普拉提/痛点/肩颈", "普拉提/痛点/久坐", "普拉提/利益点/镜子"]

    def test_按名字升序(self):
        items = page_of(ROWS, MaterialQuery(sort="name"))["items"]

        assert [item["filename"] for item in items] == ["Shoulder.MP4", "久坐.mp4", "肩颈.mp4"]

    def test_按名字降序(self):
        items = page_of(ROWS, MaterialQuery(sort="name_desc"))["items"]

        assert [item["filename"] for item in items] == ["肩颈.mp4", "久坐.mp4", "Shoulder.MP4"]

    def test_按加入时间正序(self):
        items = page_of(ROWS, MaterialQuery(sort="added_asc"))["items"]

        assert [item["asset_id"] for item in items] == [
            "普拉提/利益点/镜子", "普拉提/痛点/久坐", "普拉提/痛点/肩颈"]

    def test_按时长升序(self):
        items = page_of(ROWS, MaterialQuery(sort="duration"))["items"]

        assert [item["duration_sec"] for item in items] == [1.0, 1.5, 2.0]

    def test_按用过次数降序(self):
        items = page_of(ROWS, MaterialQuery(sort="used"))["items"]

        assert items[0]["used_count"] == 2

    def test_推荐排序_用得少的优先_同次数新的优先(self):
        items = page_of(ROWS, MaterialQuery(sort="recommended"))["items"]

        # 两条没用过：21:00 那条比 19:00 新
        assert [item["asset_id"] for item in items[:2]] == [
            "普拉提/痛点/肩颈", "普拉提/利益点/镜子"]


class TestPageAndFacets:
    def test_分页带总数(self):
        result = page_of(ROWS, MaterialQuery(limit=2, offset=1))

        assert result["total"] == 3
        assert len(result["items"]) == 2

    def test_分面忽略搜索词和分类_但按项目统计(self):
        result = page_of(ROWS, MaterialQuery(project="普拉提", category="利益点",
                                             q="久坐"))
        facets = result["facets"]

        assert result["total"] == 0
        assert facets["total"] == 3
        assert {item["name"]: item["count"] for item in facets["categories"]} == {
            "痛点": 2, "利益点": 1}
        assert facets["unprofiled"] == 2
        assert facets["tags"] == [{"name": "久坐", "count": 1}, {"name": "沙发", "count": 1},
                                  {"name": "对镜", "count": 1}]

    def test_分面跟着_unused_过滤(self):
        facets = page_of(ROWS, MaterialQuery(unused=True))["facets"]

        assert facets["total"] == 2


class TestOverview:
    def test_按项目分类统计(self):
        result = overview_of(ROWS, CATALOG)

        assert result["total"] == 3
        assert result["unprofiled"] == 2
        putti = result["projects"][0]
        assert putti["id"] == "普拉提"
        assert putti["teacher"] == "示例老师甲"
        assert putti["teachers"] == ["示例老师甲"]
        assert putti["total"] == 3
        assert {item["name"]: item["count"] for item in putti["categories"]} == {
            "痛点": 2, "利益点": 1}

    def test_配置里有但磁盘上没有的分类也列出来(self):
        result = overview_of([], CATALOG)

        assert [item["count"] for item in result["projects"][0]["categories"]] == [0, 0]
