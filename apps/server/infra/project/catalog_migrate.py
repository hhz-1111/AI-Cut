"""把新版内置分类补进用户已有的 `config/projects.json`。

为什么需要：升级安装**不会覆盖** projects.json（怕冲掉同事自己加的分类、改过的说明），
但 2026-11-09 的分类树给「利益点 / 痛点」加了子分类（`children`）。老配置没这个字段，
界面上就一直没有子分类。

做法：启动时拿"出厂配置"（`config/projects.defaults.json`，打包时生成）和用户配置比 version，
低就做一次性合并：
  · 只补缺失的键（目前是子分类），不改用户已有的说明、分类、顺序；
  · 用户删掉的分类/子分类不会被复活；
  · 合并后把 version 升到出厂版本，之后不再动它。

合并失败（文件坏了/没权限）只是这次不补，不该拦住服务启动 —— 但读配置本身会由
config._load_catalog 给人话报错，这里不重复处理。
"""

import json
from pathlib import Path
from .json_io import write_json_atomic


def merge_catalog_defaults(user_file, defaults_file) -> bool:
    """用户配置版本低于出厂版本时，把缺失的子分类补进去。返回是否真的改了文件。"""
    user_path = Path(user_file)
    defaults_path = Path(defaults_file)
    if not user_path.is_file() or not defaults_path.is_file():
        return False
    try:
        user = json.loads(user_path.read_text(encoding="utf-8"))
        defaults = json.loads(defaults_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(user, dict) or not isinstance(defaults, dict):
        return False
    if _version(user.get("version")) >= _version(defaults.get("version")):
        return False

    changed = _merge_projects(user, defaults)
    version = defaults.get("version")
    if version is not None:
        user["version"] = version
        changed = True
    if changed:
        _write_atomic(user_path, user)
    return changed


def _merge_projects(user: dict, defaults: dict) -> bool:
    """只往已存在的项目/分类里补，不新增项目，也不复活被删的分类。"""
    projects = user.get("projects")
    if not isinstance(projects, list):
        return False
    by_id = {str(row.get("id", "")).strip(): row
             for row in projects if isinstance(row, dict)}
    changed = False
    for default in defaults.get("projects") or []:
        if not isinstance(default, dict):
            continue
        target = by_id.get(str(default.get("id", "")).strip())
        if target is None:
            continue
        changed |= _merge_categories(target.get("categories"),
                                     default.get("categories"))
    return changed


def _merge_categories(user_categories, default_categories) -> bool:
    if not isinstance(user_categories, dict) or not isinstance(default_categories, dict):
        return False
    changed = False
    for name, default in default_categories.items():
        target = user_categories.get(name)
        if not isinstance(target, dict) or not isinstance(default, dict):
            continue
        changed |= _merge_children(target, default.get("children"))
    return changed


def _merge_children(target: dict, default_children) -> bool:
    """给一个分类补缺失的子分类；用户已有的子分类（含自己加的）原样保留。"""
    names = _child_names(default_children)
    if not names:
        return False
    children = target.get("children")
    if children is None:
        children = {}
        target["children"] = children
    if isinstance(children, dict):
        changed = False
        for name in names:
            if name not in children:
                children[name] = {}
                changed = True
        return changed
    if isinstance(children, list):
        changed = False
        existing = {str(item) for item in children}
        for name in names:
            if name not in existing:
                children.append(name)
                changed = True
        return changed
    return False


def _child_names(value) -> list[str]:
    if isinstance(value, dict):
        return [str(name) for name in value]
    if isinstance(value, (list, tuple)):
        return [str(name) for name in value]
    return []


def _version(value) -> tuple[int, ...]:
    """配置版本号比较用；坏值当 0，保证老配置一定会尝试合并一次。"""
    parts = []
    for piece in str(value or "0").split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _write_atomic(path: Path, data: dict) -> None:
    write_json_atomic(path, data)
