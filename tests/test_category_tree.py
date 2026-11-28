"""分类树（子分类）的领域 + 接口契约测试。

P4-1（配置与领域）：Category.children、分类**路径**（`利益点/腰腹`）、
`parent_of` / `category_scope` / `canonical_category`、老师身份按父级判、
`location_of` 支持三级目录、未登记子目录按父分类处理。
P4-2（素材库与接口）：列表/总览按路径、`?category=` 传父返回父+子、
上传/移动接受分类路径、删父分类连子树一起进回收站。
"""

import json
from dataclasses import asdict
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.video.project import (
    Category,
    ProjectCatalog,
    is_material,
    location_of,
    normalize_category_path,
    parent_of,
    remove_category,
)
from server.infra.config import AppConfig

ROOT = Path(__file__).resolve().parent.parent

TREE = {
    "projects": [
        {"id": "普拉提", "teacher": "示例老师甲", "teachers": ["示例老师甲"],
         "teacher_categories": ["老师单人体式"],
         "categories": {
             "老师单人体式": {"note": "只有示例老师甲老师一个人演示"},
             "利益点": {"note": "身材/状态展示", "children": {"腰腹": {}, "手臂": {}}},
             "痛点": {"note": "哪里不舒服", "children": {"肩颈酸痛": {}}},
             "素人体式": {"note": "普通素人做动作，不是老师"},
         }},
    ]
}


def _catalog() -> ProjectCatalog:
    return ProjectCatalog.from_dict(TREE)


def _project():
    return _catalog().by_id("普拉提")


class TestPathParsing:
    def test_两级目录还是项目加分类(self):
        assert location_of("普拉提/利益点/10月17日(1)") == ("普拉提", "利益点")

    def test_三级目录得到分类路径(self):
        assert location_of("普拉提/利益点/腰腹/10月17日(1)") == ("普拉提", "利益点/腰腹")

    def test_库根文件没有项目和分类(self):
        assert location_of("sample_v01") == ("", "")

    def test_反斜杠也认(self):
        assert location_of("普拉提\\利益点\\腰腹\\a") == ("普拉提", "利益点/腰腹")

    def test_parent_of_取第一段(self):
        assert parent_of("利益点/腰腹") == "利益点"
        assert parent_of("利益点") == "利益点"
        assert parent_of("") == ""

    def test_分类路径逐段校验(self):
        assert normalize_category_path("利益点/腰腹") == "利益点/腰腹"
        assert normalize_category_path(" 利益点 / 腰腹 ") == "利益点/腰腹"
        with pytest.raises(ValueError):
            normalize_category_path("")
        with pytest.raises(ValueError):
            normalize_category_path("利益点/..")
        with pytest.raises(ValueError):
            normalize_category_path(".")


class TestTreeLookup:
    def test_is_category_认父也认子(self):
        project = _project()

        assert project.is_category("利益点")
        assert project.is_category("利益点/腰腹")
        assert not project.is_category("利益点/不存在")
        assert not project.is_category("手臂")  # 没有归属父级，不能只写叶子名
        assert not project.is_category("")

    def test_note_of_子分类说明为空(self):
        project = _project()

        assert project.note_of("利益点") == "身材/状态展示"
        assert project.note_of("利益点/腰腹") == ""
        assert project.note_of("没登记") == ""

    def test_label_of_返回叶子名(self):
        project = _project()

        assert project.label_of("利益点") == "利益点"
        assert project.label_of("利益点/腰腹") == "腰腹"
        assert project.label_of("") == ""

    def test_category_names_只有顶层(self):
        project = _project()

        assert project.category_names == ("老师单人体式", "利益点", "痛点", "素人体式")
        assert "利益点/腰腹" in project.category_paths

    def test_老师身份按父级判(self):
        project = _project()

        assert project.is_teacher_category("老师单人体式") is True
        assert project.is_teacher_category("老师单人体式/任意子类") is True  # 父级登记过
        assert project.is_teacher_category("素人体式") is False
        assert project.is_teacher_category("利益点/腰腹") is False
        assert project.is_teacher_category("") is False


class TestCategoryScope:
    def test_父分类返回父加全部子_父在前(self):
        assert _project().category_scope("利益点") == ("利益点", "利益点/腰腹", "利益点/手臂")

    def test_传子分类返回它那一整棵(self):
        """配镜范围由父级定：子分类进来也拿到同一套 scope。"""
        assert _project().category_scope("利益点/腰腹") == (
            "利益点", "利益点/腰腹", "利益点/手臂")

    def test_扁平分类恒等(self):
        assert _project().category_scope("素人体式") == ("素人体式",)

    def test_未知分类返回空(self):
        project = _project()

        assert project.category_scope("没登记") == ()
        assert project.category_scope("") == ()
        assert project.category_scope("野项目/野分类") == ()


class TestCanonical:
    def test_登记过的路径原样返回(self):
        project = _project()

        assert project.canonical_category("利益点") == "利益点"
        assert project.canonical_category("利益点/腰腹") == "利益点/腰腹"

    def test_未登记子目录按父分类(self):
        project = _project()

        assert project.canonical_category("利益点/这层没登记") == "利益点"

    def test_已登记子分类下面再加一层_落到最近父级(self):
        assert _project().canonical_category("利益点/腰腹/更深一层") == "利益点/腰腹"

    def test_父级都没登记就是空(self):
        project = _project()

        assert project.canonical_category("没登记") == ""
        assert project.canonical_category("没登记/子目录") == ""
        assert project.canonical_category("") == ""

    def test_未登记子目录仍算空镜_不丢素材(self):
        project = _project()

        assert is_material("普拉提", "利益点/这层没登记", _catalog()) is True
        assert is_material("普拉提", "利益点/腰腹", _catalog()) is True
        assert is_material("普拉提", "没登记", _catalog()) is False
        assert is_material("普拉提", "", _catalog()) is False
        assert is_material("没这个项目", "利益点", _catalog()) is False


class TestOldConfigMigration:
    """老扁平配置（没有 children）的行为必须一点不变。"""

    FLAT = {"projects": [
        {"id": "普拉提", "categories": {"利益点": "身材和价格",
                                        "痛点": {"note": "不舒服", "short": "痛点"}}},
    ]}

    def test_asdict_原有字段不变_只多一个空children(self):
        project = ProjectCatalog.from_dict(self.FLAT).by_id("普拉提")
        rows = [asdict(item) for item in project.categories]

        # 字面 asdict 必然多出 children 字段（它是 dataclass 字段），但值恒为空 tuple；
        # 老配置的 name/note/short/顺序一个都没变。
        assert rows[0] == {"name": "利益点", "note": "身材和价格",
                           "short": "", "children": ()}
        assert rows[1]["short"] == "痛点"
        assert project.category_names == ("利益点", "痛点")
        assert project.category_paths == ("利益点", "痛点")
        assert project.category_scope("利益点") == ("利益点",)
        assert project.canonical_category("利益点") == "利益点"
        assert project.canonical_category("利益点/子目录") == "利益点"

    def test_老写法加分类不会写children(self):
        from server.domain.video.project import add_category

        updated, _ = add_category(self.FLAT, "普拉提", "新分类", note="说明")
        row = updated["projects"][0]["categories"]["利益点"]
        assert "children" not in row
        assert updated["projects"][0]["categories"]["新分类"] == {"note": "说明"}


class TestConfigFile:
    def test_四组子分类共33个_父在前_顺序按配置(self):
        data = json.loads((ROOT / "config" / "projects.json").read_text(encoding="utf-8"))
        catalog = ProjectCatalog.from_dict(data)
        pulati = catalog.by_id("普拉提")
        yujia = catalog.by_id("瑜伽")

        assert [item.name for item in pulati.find_category("利益点").children] == [
            "肩颈", "手臂", "臀腿", "腰腹", "肩背", "全身", "走路背影"]
        assert [item.name for item in pulati.find_category("痛点").children] == [
            "肥胖", "肩颈酸痛", "脸色差", "身材差", "手臂粗壮",
            "头疼", "腿部关节", "妈妈臀", "胸闷", "腰酸背痛"]
        assert [item.name for item in yujia.find_category("利益点").children] == [
            "走路背影", "气色", "肩颈", "腰背", "腿脚", "身体展示"]
        assert [item.name for item in yujia.find_category("痛点").children] == [
            "肩颈酸痛", "腰酸背痛", "膝盖酸软", "胸闷气短", "面色暗黄", "头晕头疼"]
        assert [item.name for item in pulati.find_category("素人体式").children] == [
            "单人练习", "双人练习"]
        assert [item.name for item in yujia.find_category("素人体式").children] == [
            "单人练习", "双人练习"]
        assert sum(len(item.children) for project in catalog.projects
                   for item in project.categories) == 33


class TestRemoveCategory:
    def test_删父分类_config连子分类一起删(self):
        updated, catalog = remove_category(json.loads(json.dumps(TREE)), "普拉提", "利益点")
        project = catalog.by_id("普拉提")

        assert "利益点" not in updated["projects"][0]["categories"]
        assert project.is_category("利益点") is False
        assert project.is_category("利益点/腰腹") is False
        assert project.is_category("痛点") is True

    def test_删子分类不连累父分类和兄弟(self):
        updated, catalog = remove_category(json.loads(json.dumps(TREE)), "普拉提",
                                           "利益点/腰腹")
        project = catalog.by_id("普拉提")

        assert project.is_category("利益点") is True
        assert project.is_category("利益点/腰腹") is False
        assert project.is_category("利益点/手臂") is True
        # 子分类删空了就把 children 键收掉，配置别留空壳
        assert (updated["projects"][0]["categories"]["利益点"] or {}).get("children")

    def test_删到子分类空了也不报错(self):
        updated, catalog = remove_category(json.loads(json.dumps(TREE)), "普拉提",
                                           "痛点/肩颈酸痛")
        assert catalog.by_id("普拉提").is_category("痛点") is True
        assert "children" not in updated["projects"][0]["categories"]["痛点"]


# ---------------- 接口层：上传 / 列表 / 移动 / 删父分类 ----------------


def _put(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source.read_bytes())


@pytest.fixture()
def env(tmp_path, clip_factory):
    """一棵带子分类的素材库：父分类一条、子分类一条、未登记子目录一条、痛点一条、源片一条。"""
    library = tmp_path / "library"
    _put(clip_factory("父.mp4", "AA0000", 30), library / "普拉提/利益点/父.mp4")
    _put(clip_factory("子.mp4", "00AA00", 30), library / "普拉提/利益点/腰腹/子.mp4")
    _put(clip_factory("野.mp4", "0000AA", 30), library / "普拉提/利益点/野子/野.mp4")
    _put(clip_factory("痛.mp4", "AAAA00", 30), library / "普拉提/痛点/痛.mp4")
    _put(clip_factory("源.mp4", "CCCCCC", 30), library / "普拉提/源片/源.mp4")
    projects_file = tmp_path / "config" / "projects.json"
    projects_file.parent.mkdir(parents=True)
    projects_file.write_text(json.dumps(TREE, ensure_ascii=False), encoding="utf-8")
    config = AppConfig(projects_dir=tmp_path / "projects", library_dir=library,
                       output_dir=tmp_path / "output",
                       projects=ProjectCatalog.from_dict(TREE),
                       projects_file=projects_file, vision_api_key="")
    client = TestClient(create_app(config))
    return client, library, projects_file


def _items(client, **params) -> list[dict]:
    return client.get("/api/library/materials", params=params).json()["items"]


def _ids(items) -> set[str]:
    return {item["asset_id"] for item in items}


class TestLibraryList:
    def test_列表返回分类路径_子分类显示叶子短名(self, env):
        client, _, _ = env
        rows = {item["asset_id"]: item for item in _items(client)}

        assert rows["普拉提/利益点/腰腹/子"]["category"] == "利益点/腰腹"
        assert rows["普拉提/利益点/腰腹/子"]["category_short"] == "腰腹"
        assert rows["普拉提/利益点/腰腹/子"]["category_warning"] == ""

    def test_未登记子目录按父分类_并给黄条提示(self, env):
        client, _, _ = env
        rows = {item["asset_id"]: item for item in _items(client)}
        row = rows["普拉提/利益点/野子/野"]

        assert row["category"] == "利益点", "未登记子目录不能消失，按父分类用"
        assert row["is_material"] is True
        assert "野子" in row["category_warning"]
        assert "利益点" in row["category_warning"]

    def test_按父分类筛出父加子(self, env):
        client, _, _ = env

        assert _ids(_items(client, category="利益点")) == {
            "普拉提/利益点/父", "普拉提/利益点/腰腹/子", "普拉提/利益点/野子/野"}

    def test_按子分类只筛这个子类(self, env):
        client, _, _ = env

        assert _ids(_items(client, category="利益点/腰腹")) == {"普拉提/利益点/腰腹/子"}

    def test_总览父类只算直属_子类单独列(self, env):
        """计数口径和前端对齐：父级 count 是直属，子级放在 children 里前端自己求和。"""
        client, _, _ = env
        body = client.get("/api/library").json()
        categories = {item["name"]: item for item in body["projects"][0]["categories"]}

        # 利益点直属 = 父.mp4 + 未登记子目录的野.mp4（按父分类处理）；腰腹的 1 条不算进来
        assert categories["利益点"]["count"] == 2
        assert categories["利益点"]["unprofiled"] == 2
        assert categories["利益点"]["children"] == [
            {"name": "利益点/腰腹", "short": "腰腹", "count": 1, "unprofiled": 1},
            {"name": "利益点/手臂", "short": "手臂", "count": 0, "unprofiled": 0},
        ]
        assert categories["痛点"]["count"] == 1
        assert categories["痛点"]["children"] == [
            {"name": "痛点/肩颈酸痛", "short": "肩颈酸痛", "count": 0, "unprofiled": 0}]
        assert body["total"] == 4  # 源片不算素材

    def test_旧素材接口也按父分类筛(self, env):
        client, _, _ = env
        body = client.get("/api/materials", params={"category": "利益点"}).json()

        assert len(body) == 3
        assert {item["category"] for item in body} == {"利益点", "利益点/腰腹"}


class TestUploadPath:
    def test_传到子分类_按路径建目录(self, env, clip_factory):
        client, library, _ = env
        clip = clip_factory("新.mp4", "123456", 30).read_bytes()

        response = client.post(
            "/api/materials/upload",
            data={"project": "普拉提", "category": "利益点/腰腹", "uploader": "小周"},
            files={"file": ("新.mp4", clip, "video/mp4")})

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["category"] == "利益点/腰腹"
        assert body["category_short"] == "腰腹"
        assert body["asset_id"] == "普拉提/利益点/腰腹/新"
        assert (library / "普拉提/利益点/腰腹/新.mp4").is_file()

    def test_传到没登记的子分类给422(self, env, clip_factory):
        client, _, _ = env
        clip = clip_factory("新2.mp4", "654321", 30).read_bytes()

        response = client.post(
            "/api/materials/upload",
            data={"project": "普拉提", "category": "利益点/野子"},
            files={"file": ("新2.mp4", clip, "video/mp4")})

        assert response.status_code == 422
        assert "分类" in response.json()["detail"]

    def test_分类路径带点点给422(self, env, clip_factory):
        client, library, _ = env
        clip = clip_factory("新3.mp4", "111111", 30).read_bytes()

        response = client.post(
            "/api/materials/upload",
            data={"project": "普拉提", "category": "利益点/../痛点"},
            files={"file": ("新3.mp4", clip, "video/mp4")})

        assert response.status_code == 422
        assert not (library / "普拉提/痛点/新3.mp4").exists()


class TestMoveToChild:
    def test_移到子分类_文件换目录(self, env):
        client, library, _ = env

        response = client.post("/api/materials/move", json={
            "asset_ids": ["普拉提/利益点/父"], "project": "普拉提",
            "category": "利益点/腰腹"})

        assert response.status_code == 200, response.text
        moved = response.json()["moved"]
        assert len(moved) == 1
        assert moved[0]["category"] == "利益点/腰腹"
        assert moved[0]["category_short"] == "腰腹"
        assert (library / "普拉提/利益点/腰腹/父.mp4").is_file()
        assert not (library / "普拉提/利益点/父.mp4").exists()

    def test_移到没登记的子分类整批不动(self, env):
        client, library, _ = env

        response = client.post("/api/materials/move", json={
            "asset_ids": ["普拉提/利益点/父"], "project": "普拉提",
            "category": "利益点/野子"})

        assert response.status_code == 422
        assert (library / "普拉提/利益点/父.mp4").is_file()


class TestDeleteParent:
    def test_删父分类_子树素材全进回收站_配置连子类删(self, env):
        client, _, projects_file = env

        response = client.delete("/api/catalog/categories",
                                 params={"project": "普拉提", "name": "利益点"})

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["subcategories"] == 2, "腰腹 + 手臂 两个子分类"
        assert body["materials"] == 3
        assert body["trashed"] == 3
        trash = client.get("/api/library/trash").json()["items"]
        assert len(trash) == 3
        saved = json.loads(projects_file.read_text(encoding="utf-8"))
        assert "利益点" not in saved["projects"][0]["categories"]

    def test_回收站保留原路径_恢复能回子分类(self, env):
        client, library, _ = env
        client.delete("/api/catalog/categories",
                      params={"project": "普拉提", "name": "利益点"})
        trash = client.get("/api/library/trash").json()["items"]
        target = next(item for item in trash if item["asset_id"] == "普拉提/利益点/腰腹/子")

        response = client.post(f"/api/library/trash/{target['trash_id']}/restore")

        assert response.status_code == 200, response.text
        assert (library / "普拉提/利益点/腰腹/子.mp4").is_file()

    def test_删子分类只动它自己(self, env):
        client, _, projects_file = env

        response = client.delete("/api/catalog/categories",
                                 params={"project": "普拉提", "name": "利益点/腰腹"})

        assert response.status_code == 200, response.text
        assert response.json()["trashed"] == 1
        saved = json.loads(projects_file.read_text(encoding="utf-8"))
        categories = saved["projects"][0]["categories"]
        assert "利益点" in categories
        assert "腰腹" not in categories["利益点"].get("children", {})
        assert "手臂" in categories["利益点"]["children"]


def test_category_children_默认空tuple():
    """直接构造 Category 时 children 可省略（老调用方不受影响）。"""
    assert Category(name="利益点").children == ()
