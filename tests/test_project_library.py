"""项目识别 + 新素材库（项目/分类两层）的索引测试。

这两块合在一起测，是因为「源片放哪个项目」和「空镜在哪个分类」是同一份路径约定：
位置先定项目，分类决定它能不能当空镜。
"""

import json

import pytest

from server.domain.render.assets import AssetNotFound
from server.domain.video.project import (
    ProjectCatalog,
    detect_project,
    is_material,
    location_of,
)
from server.domain.video.project_audit import audit_projects
from server.infra.media import LocalLibrary

CATALOG = ProjectCatalog.from_dict({
    "projects": [
        {"id": "普拉提", "teacher": "示例老师甲", "keywords": ["普拉提"],
         "teacher_categories": ["示例老师甲老师动作"],
         "categories": {"示例老师甲老师动作": "示例老师甲本人在演示",
                        "利益点": "身材和价格这类利益点"}},
        {"id": "瑜伽", "teacher": "示例老师乙", "keywords": ["瑜伽", "经络"],
         "teacher_categories": ["示例老师乙老师动作"],
         "categories": {"示例老师乙老师动作": "示例老师乙本人在演示",
                        "利益点": "身材和价格这类利益点"}},
    ]
})


class TestLocation:
    def test_库根文件没有项目也没有分类(self):
        assert location_of("sample_v01") == ("", "")

    def test_两级目录拆成项目和分类(self):
        assert location_of("瑜伽/利益点/10月17日 (1)(20)") == ("瑜伽", "利益点")

    def test_项目根下的文件算源片区(self):
        """源片放项目文件夹里、但不在任何空镜分类下 —— 用户要求两边分开。"""
        assert location_of("瑜伽/测试素材/v01") == ("瑜伽", "测试素材")

    def test_登记过分类才算空镜(self):
        assert is_material("普拉提", "示例老师甲老师动作", CATALOG) is True

    def test_没登记的分类不能当空镜(self):
        assert is_material("普拉提", "测试素材", CATALOG) is False
        assert is_material("别的项目", "利益点", CATALOG) is False
        assert is_material("", "", CATALOG) is False


class TestDetectProject:
    def test_位置最硬_放进项目文件夹就直接定(self):
        guess = detect_project("五六十岁的女生", CATALOG, source_project="瑜伽")

        assert guess.project_id == "瑜伽"
        assert "项目文件夹" in guess.evidence

    def test_文案提到普拉提就认普拉提(self):
        guess = detect_project("而我的普拉提呢，就不一样了", CATALOG)

        assert guess.project_id == "普拉提"
        assert "文案" in guess.evidence

    def test_文案提到经络认瑜伽(self):
        assert detect_project("五行经络瑜伽课程", CATALOG).project_id == "瑜伽"

    def test_文案提到老师名字也认项目(self):
        assert detect_project("大家好，我是示例老师乙", CATALOG).project_id == "瑜伽"
        assert detect_project("我是示例老师甲老师，教了17年", CATALOG).project_id == "普拉提"
        assert "文案" in detect_project("我是示例老师乙", CATALOG).evidence

    def test_文案没提方向就用认脸兜底(self):
        guess = detect_project("五六十岁的女生别再跑了", CATALOG, face_person="示例老师乙")

        assert guess.project_id == "瑜伽"
        assert "认脸" in guess.evidence

    def test_文案优先于认脸(self):
        """文案比认脸稳：口播段里老师常常不在画面，认脸会认到演员。"""
        guess = detect_project("我的普拉提课", CATALOG, face_person="示例老师乙")

        assert guess.project_id == "普拉提"

    def test_都认不出就空着_由人确认(self):
        guess = detect_project("今天天气不错", CATALOG)

        assert guess.found is False
        assert guess.project_id == ""

    def test_文案里两个方向都提_取提到次数多的(self):
        guess = detect_project("普拉提和瑜伽的区别，瑜伽更柔和，瑜伽不伤膝盖", CATALOG)

        assert guess.project_id == "瑜伽"


class TestProjectLibrary:
    @pytest.fixture()
    def root(self, tmp_path):
        for relative in ("瑜伽/利益点/10月17日(1).mp4",
                         "瑜伽/示例老师乙老师动作/a.mp4",
                         "瑜伽/测试素材/源片.mp4",
                         "普拉提/利益点/10月17日(1).mp4",
                         "sample_v01.mp4"):
            target = tmp_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fake")
        return tmp_path

    def test_子目录用相对路径当id_同名不再撞车(self, root):
        library = LocalLibrary.scan(root)

        assert "瑜伽/利益点/10月17日(1)" in library.keys()
        assert "普拉提/利益点/10月17日(1)" in library.keys()

    def test_库根老素材的id不变(self, root):
        assert LocalLibrary.scan(root).path_of("sample_v01").endswith("sample_v01.mp4")

    def test_能带出项目和分类(self, root):
        entries = {entry.asset_id: entry for entry in LocalLibrary.scan(root).entries()}

        entry = entries["瑜伽/示例老师乙老师动作/a"]
        assert (entry.project, entry.category) == ("瑜伽", "示例老师乙老师动作")

    def test_项目根下的源片位置对得上(self, root):
        entry = next(item for item in LocalLibrary.scan(root).entries()
                     if item.asset_id == "瑜伽/测试素材/源片")
        assert (entry.project, entry.category) == ("瑜伽", "测试素材")

    def test_manifest起的别名也带出真实位置(self, root):
        """别名不带目录，但位置要按文件真实路径算，不能把空镜当成源片。"""
        (root / "manifest.json").write_text(
            json.dumps({"old_id": "瑜伽/利益点/10月17日(1).mp4"}), encoding="utf-8")

        entry = next(item for item in LocalLibrary.scan(root).entries()
                     if item.asset_id == "old_id")
        assert (entry.project, entry.category) == ("瑜伽", "利益点")

    def test_同一个id指到两个文件要报错(self, root):
        """相对路径已经能把重名分开；只有在同一位置放了 .mp4 和 .mov 才算真冲突。"""
        (root / "瑜伽/利益点/x.mp4").write_bytes(b"fake")
        (root / "瑜伽/利益点/x.mov").write_bytes(b"fake")

        with pytest.raises(AssetNotFound) as err:
            LocalLibrary.scan(root)

        assert "重名文件" in str(err.value)

NEW_PROJECT = {
    "projects": [
        {"id": "太极八段锦", "teachers": ["示例老师丙", "助教小周"], "keywords": ["太极", "八段锦"],
         "teacher_categories": ["老师动作"],
         "categories": {"老师动作": {"note": "老师本人演示"},
                        "站桩": {"note": "站桩特写"}}},
        {"id": "普拉提", "teacher": "示例老师甲", "keywords": ["普拉提"],
         "teacher_categories": ["示例老师甲老师动作"],
         "categories": {"示例老师甲老师动作": "老写法：只写说明也行"}},
    ]
}


class TestNewProjectConfig:
    """加新项目 = 改配置；这些测试守的就是"代码里不许再写死某个项目"。"""

    def test_项目可以配多个老师(self):
        catalog = ProjectCatalog.from_dict(NEW_PROJECT)
        project = catalog.by_id("太极八段锦")

        assert project.teacher_names == ("示例老师丙", "助教小周")
        assert catalog.by_teacher("助教小周") is project

    def test_分类说明能读出来(self):
        catalog = ProjectCatalog.from_dict(NEW_PROJECT)

        assert catalog.by_id("太极八段锦").note_of("站桩") == "站桩特写"
        assert catalog.by_id("太极八段锦").note_of("没登记") == ""

    def test_老的字符串分类写法继续能用(self):
        catalog = ProjectCatalog.from_dict(NEW_PROJECT)

        assert catalog.by_id("普拉提").note_of("示例老师甲老师动作") == "老写法：只写说明也行"


class TestAuditProjects:
    def test_库里有没登记的项目会被当源片_报error(self):
        issues = audit_projects([("新项目", "空镜")], ProjectCatalog())

        assert [issue.level for issue in issues] == ["error"]
        assert "没登记" in issues[0].message

    def test_库里有没登记的分类_报error(self):
        catalog = ProjectCatalog.from_dict(NEW_PROJECT)

        issues = audit_projects([("太极八段锦", "野分类")], catalog)

        errors = [issue.message for issue in issues if issue.level == "error"]
        assert any("野分类" in message for message in errors)

    def test_未来项目先占位_只给待办不报错(self):
        catalog = ProjectCatalog.from_dict(NEW_PROJECT)

        issues = audit_projects([], catalog)
        errors = [issue for issue in issues if issue.level == "error"]

        assert not errors
        assert any("太极八段锦" in issue.message for issue in issues)

    def test_项目缺素材分类缺文件都会提醒(self):
        catalog = ProjectCatalog.from_dict(NEW_PROJECT)

        issues = audit_projects([("太极八段锦", "老师动作")], catalog)
        messages = "；".join(issue.message for issue in issues)

        assert "站桩" in messages

    def test_没配keywords和老师分类要提醒(self):
        catalog = ProjectCatalog.from_dict({
            "projects": [{"id": "哑项目", "teacher": "某人", "categories": {}}]})

        messages = "；".join(issue.message for issue in audit_projects([], catalog))

        assert "keywords" in messages
        assert "teacher_categories" in messages

class TestConfigValidation:
    """配置写错时要当场报清楚，别等配镜时出现怪结果。"""

    def test_项目名不能带斜杠(self):
        with pytest.raises(ValueError) as err:
            ProjectCatalog.from_dict({"projects": [{"id": "瑜伽/新项目"}]})

        assert "斜杠" in str(err.value)

    def test_项目_id_不能重复(self):
        with pytest.raises(ValueError) as err:
            ProjectCatalog.from_dict({"projects": [{"id": "瑜伽"}, {"id": "瑜伽"}]})

        assert "重复" in str(err.value)

    def test_分类名不能带斜杠(self):
        with pytest.raises(ValueError) as err:
            ProjectCatalog.from_dict({"projects": [{"id": "瑜伽",
                                                   "categories": {"a/b": "说明"}}]})

        assert "分类" in str(err.value)

    def test_关键词跨项目重复要提醒(self):
        catalog = ProjectCatalog.from_dict({"projects": [
            {"id": "A", "keywords": ["瑜伽"]}, {"id": "B", "keywords": ["瑜伽"]}]})

        messages = "；".join(issue.message for issue in audit_projects([], catalog))

        assert "关键词「瑜伽」" in messages

    def test_老师跨项目重复要提醒(self):
        catalog = ProjectCatalog.from_dict({"projects": [
            {"id": "A", "teacher": "王老师"}, {"id": "B", "teacher": "王老师"}]})

        messages = "；".join(issue.message for issue in audit_projects([], catalog))

        assert "王老师" in messages and "认脸" in messages
