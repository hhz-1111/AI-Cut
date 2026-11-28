"""判断两个素材库分类是不是"同一大类"。

分类是用户自己起的名字（"示例老师甲老师单人体式"/"大场景带练"），
配镜打分需要知道两个分类是不是观众眼里的同一类画面，
所以看分类名 + 用户写的说明里的关键词，不写死分类名。
"""

from .project import Project

#: 分类的"大类"关键词：分类名/说明里出现这些词就归到同一大类。
CATEGORY_FAMILIES = (
    ("teacher", ("老师", "讲师", "示范", "教学")),
    ("student", ("素人", "学员", "跟练", "居家", "手机")),
    ("large", ("大场景", "多人", "集体", "舞台", "大教室", "群练")),
    ("outdoor", ("户外", "跑步", "广场舞", "跳舞")),
    ("benefit", ("利益点", "身材", "体态", "价格", "优惠")),
    ("pain", ("痛点", "酸痛", "久坐", "赘肉", "腿", "肥胖", "不健康")),
    ("grid", ("多宫格", "分屏")),
)


def same_family(first: str, second: str, project: Project | None = None) -> bool:
    """两个分类是不是同一大类（看分类名 + 用户写的说明里的关键词）。"""
    left = _family_text(first, project)
    right = _family_text(second, project)
    for _family, words in CATEGORY_FAMILIES:
        if any(word in left for word in words) and any(word in right for word in words):
            return True
    return False


def _family_text(category: str, project: Project | None) -> str:
    note = project.note_of(category) if project is not None else ""
    return f"{category} {note}"
