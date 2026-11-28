"""子分类判定：没有子分类时不调模型、不花钱；有子分类时只认清单里的叶子。

这里不联网：`hints_of` 在"没有任何子分类"时必须提前返回，不走到 ask_json。
"""

from server.domain.video.project import Category, Project
from server.infra.video import subcategory_labeler


def flat_project() -> Project:
    return Project(id="普拉提", categories=(Category("利益点", "身材"), Category("痛点", "酸痛")))


def tree_project() -> Project:
    return Project(id="普拉提", categories=(
        Category("利益点", "身材", children=(Category("腰腹"), Category("手臂"))),))


def test_没有子分类时不调用模型直接返回空(tmp_path):
    rows = [{"start_frame": 0, "text": "肚子的肉", "category": "利益点"}]
    got = subcategory_labeler.hints_of("a@b", rows, flat_project(),
                                       tmp_path / "hints.json", key="")
    assert got == {}


def test_子类清单解码只认当前清单里的名字():
    rows = [{"start_frame": 10, "text": "肚子的肉", "category": "利益点"}]
    prepared = [subcategory_labeler._row(rows[0], tree_project())]
    assert prepared[0]["children"] == ["利益点/腰腹", "利益点/手臂"]
    decoded = subcategory_labeler._decode(["腰腹", "不存在的子类"], prepared)
    assert decoded == {10: "利益点/腰腹"}


def test_子类清单变了签名就变():
    rows = [{"start_frame": 0, "text": "x", "category": "利益点"}]
    wide = [subcategory_labeler._row(rows[0], tree_project())]
    narrowed = Project(id="普拉提", categories=(
        Category("利益点", "身材", children=(Category("腰腹"),)),))
    narrow = [subcategory_labeler._row(rows[0], narrowed)]
    assert subcategory_labeler._signature(wide) != subcategory_labeler._signature(narrow)

