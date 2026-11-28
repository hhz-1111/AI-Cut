"""素材库的两个整理操作：删分类、把素材挪到别的分类。

两件事都**只动文件位置和配置，不碰内容**：
  · 删分类：分类里的素材先全部进**回收站**（误删能救回来），再从配置里删掉分类
  · 挪素材：文件在库里换目录。素材身份是"路径去后缀"，所以 id 会变 ——
    **画像缓存按内容哈希存，不用重跑**；上传人记录要跟着挪过去，别留孤儿。

为什么放 api 的支持模块：这是"调用几个件按顺序来"的编排，业务判断（分类在不在、
名合不合法）都在 domain 和 store 里。
"""

from dataclasses import replace
from pathlib import Path

from ..domain.video.project import (
    CatalogWriteError,
    is_material,
    normalize_category_path,
)
from ..infra.media import LocalLibrary, free_path, safe_filename
from .library_pages import entry_at, material_row

#: 挪素材时，目标分类里已经有同名文件就加 (2)，不会覆盖
MAX_MOVE = 200


class LibraryOpError(ValueError):
    """整理操作做不成（分类不存在、素材找不到…）。消息给人看。"""


def delete_category(state, project: str, name: str) -> dict:
    """删分类：先把里面的素材全挪进回收站，再删配置里的分类。

    删**父分类** = 删整棵子树：子分类的素材也一起进回收站（回收站记着原相对路径，
    恢复能回原位），配置里的 `children` 一起删。删子分类只动它自己。
    前端负责弹确认框，这里只按"删父=删整棵子树"执行并返回计数。
    """
    catalog = state.config.projects
    found = catalog.by_id(project)
    if found is None:
        raise LibraryOpError(f"没有「{project}」这个项目")
    try:
        path = normalize_category_path(name)
    except ValueError as exc:
        raise LibraryOpError(str(exc)) from exc
    if not found.is_category(path):
        raise LibraryOpError(f"「{project}」下没有「{path}」这个分类")

    scope = _scope_of(found, path)
    subcategories = len(scope) - 1 if "/" not in path else 0
    entries = [entry for entry in LocalLibrary.scan(state.config.library_dir).entries()
               if entry.project == project
               and _canonical_of(found, entry.category) in scope]
    meta = state.material_meta.load()
    trashed: list[dict] = []
    for entry in entries:
        record = meta.get(entry.asset_id) or {}
        trashed.append(state.trash.trash(entry, str(record.get("uploaded_by", "")),
                                         str(record.get("uploaded_at", ""))))
        state.material_meta.forget(entry.asset_id)

    try:
        catalog = state.catalog.remove_category(project, path)
    except CatalogWriteError as exc:
        # **配置写不进去就把刚挪走的放回去** —— 否则素材进了回收站、分类还在，
        # 用户只看到一句报错，素材却"凭空少了"（实测踩到过）
        for item in reversed(trashed):
            state.trash.restore(item["trash_id"])
        raise LibraryOpError(str(exc)) from exc
    state.config = replace(state.config, projects=catalog)
    return {"project": project, "category": path, "trashed": len(trashed),
            "subcategories": subcategories, "materials": len(entries)}


def _scope_of(project, path: str) -> set[str]:
    """要删的分类集合：删父 = 父 + 全部子；删子 = 只它自己。"""
    if "/" in path:
        return {path}
    return set(project.category_scope(path))


def _canonical_of(project, category: str) -> str:
    """库里的目录 → 配置认可的路径（未登记子目录落到父分类）。"""
    return project.canonical_category(category) or str(category)


def move_materials(state, asset_ids: list[str], project: str, category: str) -> dict:
    """把素材挪到另一个分类（可以跨项目）。返回成功/失败明细。

    category 是**分类路径**（`利益点` 或 `利益点/腰腹`），按段校验、不许 `..`。
    """
    found = state.config.projects.by_id(project)
    if found is None:
        raise LibraryOpError(f"没有「{project}」这个项目")
    try:
        category = normalize_category_path(category)
    except ValueError as exc:
        raise LibraryOpError(str(exc)) from exc
    if not found.is_category(category):
        raise LibraryOpError(f"「{project}」下没有「{category}」这个分类")
    if len(asset_ids) > MAX_MOVE:
        raise LibraryOpError(f"一次最多挪 {MAX_MOVE} 条")

    library = LocalLibrary.scan(state.config.library_dir)
    moved: list[dict] = []
    failed: list[dict] = []
    for asset_id in asset_ids:
        entry = _entry_of(library, asset_id, failed)
        if entry is None:
            continue
        if not is_material(entry.project, entry.category, state.config.projects):
            failed.append({"asset_id": asset_id, "reason": "这不是空镜分类里的素材"})
            continue
        if entry.project == project and entry.category == category:
            failed.append({"asset_id": asset_id, "reason": "已经在这个分类里了"})
            continue
        try:
            target = _move_file(state, entry.path, project, category)
        except OSError as exc:
            failed.append({"asset_id": asset_id, "reason": f"文件挪不动：{exc}"})
            continue

        record = state.material_meta.load().get(asset_id) or {}
        state.material_meta.forget(asset_id)
        new_entry = entry_at(state, target)
        if new_entry is None:
            failed.append({"asset_id": asset_id, "reason": "挪过去了但认不出新 id"})
            continue
        state.material_meta.record(new_entry.asset_id,
                                   str(record.get("uploaded_by", "")),
                                   str(record.get("uploaded_at", "")))
        row = material_row(state, new_entry)
        if row is not None:
            moved.append(row)

    return {"moved": moved, "failed": failed}


def _entry_of(library, asset_id: str, failed: list[dict]):
    try:
        return library.entry_of(asset_id)
    except Exception:  # noqa: BLE001 —— 素材没了也要把整批做完
        failed.append({"asset_id": asset_id, "reason": "素材库里找不到这条"})
        return None


def _move_file(state, source: Path, project: str, category: str) -> Path:
    """换到目标分类目录下。同名就加 (2)，绝不覆盖别人。"""
    folder = state.config.library_dir / project / category
    folder.mkdir(parents=True, exist_ok=True)
    target = free_path(folder, safe_filename(source.name))
    source.replace(target)
    return target
