"""素材库列表的纯逻辑：过滤、排序、分面、概览。

数据从哪来（扫盘、ffprobe、画像缓存）不归它管 —— 调用方把一条条 MaterialItem
形状的 dict 拼好塞进来，这里只决定"该显示哪些、按什么顺序、统计多少个"。
"""

from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class MaterialQuery:
    project: str = ""
    category: str = ""
    q: str = ""
    tag: str = ""
    min_frames: int = 0
    unused: bool = False
    profiled: bool | None = None
    uploader: str = ""
    exclude: str = ""
    sort: str = "added"
    limit: int = 48
    offset: int = 0


def page_of(rows: list[dict], query: MaterialQuery) -> dict:
    matched = sort_rows(filter_rows(rows, query), query.sort)
    return {
        "total": len(matched),
        "offset": query.offset,
        "limit": query.limit,
        "items": matched[query.offset:query.offset + query.limit],
        "facets": _facets(_facet_base(rows, query)),
    }


def filter_rows(rows: list[dict], query: MaterialQuery) -> list[dict]:
    return [row for row in rows if _matches(row, query)]


def sort_rows(rows: list[dict], sort: str) -> list[dict]:
    if sort == "name":
        return sorted(rows, key=lambda row: (row["filename"], row["asset_id"]))
    if sort == "name_desc":
        return sorted(rows, key=lambda row: (row["filename"], row["asset_id"]), reverse=True)
    if sort == "duration":
        return sorted(rows, key=lambda row: (row["duration_sec"], row["asset_id"]))
    if sort == "used":
        return sorted(rows, key=lambda row: (-row["used_count"], _added_key(row)))
    if sort == "recommended":
        # 用得越少越优先；一样少就新传的优先。两次稳定排序比拼复合键好读
        newest = sorted(rows, key=_added_key, reverse=True)
        return sorted(newest, key=lambda row: row["used_count"])
    if sort == "added_asc":
        return sorted(rows, key=_added_key)
    return sorted(rows, key=_added_key, reverse=True)


def overview_of(rows: list[dict], catalog) -> dict:
    return {"projects": [_project_overview(project, rows) for project in catalog.projects],
            "total": len(rows),
            "unprofiled": _unprofiled(rows)}


def _project_overview(project, rows: list[dict]) -> dict:
    own = [row for row in rows if row["project"] == project.id]
    return {"id": project.id, "teacher": project.teacher,
            "teachers": list(project.teacher_names),
            "total": len(own), "unprofiled": _unprofiled(own),
            "categories": [_category_overview(item, own) for item in project.categories]}


def _category_overview(category, rows: list[dict]) -> dict:
    """父分类只算**直属**素材；子分类单独列（前端自己求和，后端不汇总，避免重复计数）。

    口径和前端 `categoryTree.ts` 对齐：父的 `count` 是 `row["category"] == 父名`，
    `children` 里每个子分类的 `count` 也是直属（`row["category"] == 父/子`）。
    """
    own = [row for row in rows if row["category"] == category.name]
    return {"name": category.name, "short": category.label,
            "count": len(own), "unprofiled": _unprofiled(own),
            "children": [_child_overview(child, rows, category.name)
                         for child in category.children]}


def _child_overview(child, rows: list[dict], parent: str) -> dict:
    """一个子分类的直属计数。`name` 给完整路径（前端拿它当筛选值）。"""
    path = f"{parent}/{child.name}"
    own = [row for row in rows if row["category"] == path]
    return {"name": path, "short": child.label,
            "count": len(own), "unprofiled": _unprofiled(own)}


def _in_scope(actual: str, wanted: str) -> bool:
    """分类过滤口径：传顶层分类 = 父 + 全部子；传 `父/子` = 只那一个子类。

    等价于 `Project.category_scope`（这一层拿不到 catalog，用路径前缀表达：
    子分类路径就是 `父/子`，所以父的 scope = 等于父，或前缀是 `父/`）。
    """
    actual = str(actual or "")
    wanted = str(wanted or "").strip()
    if not wanted:
        return True
    if "/" in wanted:
        return actual == wanted
    return actual == wanted or actual.startswith(wanted + "/")


def _matches(row: dict, query: MaterialQuery) -> bool:
    if query.project and row["project"] != query.project:
        return False
    if query.category and not _in_scope(row["category"], query.category):
        return False
    if query.min_frames and row["frames"] < query.min_frames:
        return False
    if query.unused and row["used_elsewhere"]:
        return False
    if query.profiled is not None and row["profiled"] != query.profiled:
        return False
    if query.uploader and row["uploaded_by"] != query.uploader:
        return False
    if query.tag and not _has_tag(row, query.tag):
        return False
    if query.q and not _has_text(row, query.q):
        return False
    return True


def _has_tag(row: dict, tag: str) -> bool:
    wanted = tag.strip().casefold()
    return any(wanted == str(item).casefold() for item in row["tags"] + row["intents"])


def _has_text(row: dict, q: str) -> bool:
    needle = q.strip().casefold()
    fields = [row["filename"], row["summary"], row["on_screen_text"]]
    fields += row["tags"] + row["intents"]
    return any(needle in str(field).casefold() for field in fields)


def _facet_base(rows: list[dict], query: MaterialQuery) -> list[dict]:
    """分面统计的口径：按当前项目，但忽略搜索词和已选的分类/标签/思路。

    否则用户一点「痛点」，分类栏就只剩「痛点」一个选项，没法换。
    """
    return [row for row in rows
            if (not query.project or row["project"] == query.project)
            and (not query.min_frames or row["frames"] >= query.min_frames)
            and (not query.unused or not row["used_elsewhere"])
            and (query.profiled is None or row["profiled"] == query.profiled)
            and (not query.uploader or row["uploaded_by"] == query.uploader)]


def _facets(rows: list[dict]) -> dict:
    categories: dict[str, dict] = {}
    tags: Counter = Counter()
    for row in rows:
        slot = categories.setdefault(
            row["category"],
            {"name": row["category"], "short": row["category_short"], "count": 0})
        slot["count"] += 1
        tags.update(row["tags"])
    return {"categories": list(categories.values()),
            "tags": [{"name": name, "count": count} for name, count in tags.most_common()],
            "unprofiled": _unprofiled(rows),
            "total": len(rows)}


def _added_key(row: dict) -> str:
    return str(row["added_at"])


def _unprofiled(rows: list[dict]) -> int:
    return sum(1 for row in rows if not row["profiled"])
