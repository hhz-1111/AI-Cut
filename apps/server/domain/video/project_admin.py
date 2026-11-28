"""新建/维护素材库项目（一门课）。

单独一个文件：project.py 管"项目目录长什么样"，这里管"往目录里加东西"，
塞一起会超 300 行（AGENTS §2.2）。

用户 2026-11-01 定的做法：**直接拿现有项目的分类当模板**，不用另做一套模板系统。
新建的课跟老课的分类结构一样，配镜规则才通用。
"""

import copy

from .project import CatalogWriteError, ProjectCatalog, _check_name


def add_project(data: dict, project_id: str, teacher: str = "",
                keywords: list[str] | tuple[str, ...] = (),
                template: str = "") -> tuple[dict, ProjectCatalog]:
    """加一个素材库项目（一门课），分类可以从现有项目整套复制过来。

    template 给的是"照哪个项目抄分类"。抄的是分类名 + 画面说明，
    以及"哪些分类里是老师本人"—— 新项目换老师也没关系，那只是标记。
    2026-11-07 起不再抄"短名"（已经没有这个字段了）。
    """
    catalog = ProjectCatalog.from_dict(data)
    project_id = str(project_id).strip()
    _check_name(project_id, "项目", CatalogWriteError)
    if catalog.by_id(project_id) is not None:
        raise CatalogWriteError(f"已经有「{project_id}」这个项目了")

    categories: dict = {}
    teacher_categories: list[str] = []
    if template:
        source = catalog.by_id(str(template).strip())
        if source is None:
            raise CatalogWriteError(f"没有「{template}」这个模板项目")
        categories = {item.name: {"note": item.note} for item in source.categories}
        teacher_categories = [name for name in source.teacher_categories
                              if name in categories]

    teachers = [teacher] if teacher else []
    updated = copy.deepcopy(data or {})
    updated.setdefault("projects", []).append({
        "id": project_id,
        "teacher": teacher,
        "teachers": teachers,
        "keywords": [str(word) for word in keywords if str(word).strip()],
        "teacher_categories": teacher_categories,
        "categories": categories,
    })
    return updated, ProjectCatalog.from_dict(updated)
