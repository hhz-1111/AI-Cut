"""把素材库各处的数据拼成 MaterialItem 形状的行，以及按 asset_id 定位文件。

扫盘、探测缓存、画像缓存、上传人元数据、跨片去重是五份数据，在这里 join 一次；
domain 的过滤/排序只认拼好的行，不关心它们原来存在哪。
"""

from collections import Counter
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

from ..domain.render.assets import AssetNotFound
from ..domain.video.project import is_material
from ..infra.media import LocalLibrary, cached_library
from ..infra.video import reuse
from ..infra.video.materials import load_cache


def collect_rows(state, exclude: str = "") -> list[dict]:
    """库里所有空镜素材的列表行。exclude 是当前源片，用来算 used_elsewhere。"""
    context = _context(state, exclude)
    library = LocalLibrary.scan(state.config.library_dir)
    rows = []
    for entry in library.entries():
        if not is_material(entry.project, entry.category, state.config.projects):
            continue
        info = state.media_index.info_of(entry)
        if info is not None:
            rows.append(_row(entry, info, context))
    return rows


def material_row(state, entry) -> dict | None:
    """单条素材拼一行（上传后立刻返回用，不用把整个库再拼一遍）。"""
    info = state.media_index.info_of(entry)
    if info is None:
        return None
    return _row(entry, info, _context(state, ""))


def find_entry(state, asset_id: str):
    """asset_id → LibraryEntry。找不到给 404 人话。

    走进程内扫描缓存：素材 200+ 条时，每个详情/换素材接口都全库扫一遍太贵。
    真找不到时再全扫一次兜底 —— 网络盘/时钟异常时目录指纹可能看不出来，
    这时宁可多扫一次，也不能把刚放进库的素材报成 404。
    """
    try:
        return cached_library(state.config.library_dir).entry_of(asset_id)
    except AssetNotFound as exc:
        try:
            return LocalLibrary.scan(state.config.library_dir).entry_of(asset_id)
        except AssetNotFound:
            raise HTTPException(status_code=404, detail=f"素材 {asset_id} 找不到") from exc


def entry_at(state, path):
    """磁盘路径 → LibraryEntry。刚传上来的文件用它认 id。

    新建文件会改目录 mtime，缓存因此自动重扫，不会漏掉刚上传的这条；
    万一指纹没抓到（网络盘），再全扫一次兜底。
    """
    target = Path(path).resolve()
    for library in (cached_library(state.config.library_dir),
                    LocalLibrary.scan(state.config.library_dir)):
        for entry in library.entries():
            if entry.path.resolve() == target:
                return entry
    return None


def _context(state, exclude: str) -> dict:
    workspace = state.config.workspace_dir
    history = reuse.load_history(workspace / "reuse_history.json")
    counts: Counter = Counter()
    for hashes in history.values():
        counts.update(hashes)
    return {
        "profiles": load_cache(workspace / "materials_profile.json"),
        "meta": state.material_meta.load(),
        "counts": counts,
        "avoided": reuse.avoid_for(exclude, history),
        "catalog": state.config.projects,
    }


def _row(entry, info: dict, context: dict) -> dict:
    digest = str(info.get("content_hash", ""))
    profile = context["profiles"].get(digest) or {}
    meta = context["meta"].get(entry.asset_id) or {}
    project = context["catalog"].by_id(entry.project)
    category, warning = _category_of(entry.category, project)
    uploaded_at = str(meta.get("uploaded_at", ""))
    return {
        "asset_id": entry.asset_id,
        "filename": entry.filename,
        "width": int(info.get("width") or 0),
        "height": int(info.get("height") or 0),
        "fps": str(info.get("fps", "30")),
        "frames": int(info.get("frames") or 0),
        "duration_sec": round(float(info.get("duration_sec") or 0.0), 2),
        "has_audio": bool(info.get("has_audio")),
        "project": entry.project,
        "category": category,
        "category_short": project.label_of(category) if project else category,
        "category_warning": warning,
        "is_material": True,
        "content_hash": digest,
        "profiled": digest in context["profiles"],
        "used_elsewhere": digest in context["avoided"],
        "summary": str(profile.get("summary", "")),
        "tags": list(profile.get("tags") or []),
        "intents": list(profile.get("intents") or []),
        "on_screen_text": str(profile.get("on_screen_text", "")),
        **_visual_fields(profile, entry.category, project),
        "uploaded_by": str(meta.get("uploaded_by", "")),
        "uploaded_at": uploaded_at,
        "added_at": uploaded_at or _mtime_iso(entry.path),
        "used_count": int(context["counts"].get(digest, 0)),
    }


def _category_of(raw: str, project) -> tuple[str, str]:
    """库里目录名 → (配置认可的分类路径, 提示语)。

    未登记的子目录**按父分类处理**（素材不丢），同时给一条提示让用户知道
    这个子目录还没进配置 —— 前端拿 `category_warning` 显示黄条。
    """
    if project is None:
        return str(raw), ""
    canonical = project.canonical_category(raw) or str(raw)
    if canonical != raw:
        return canonical, f"子目录「{raw}」还没登记，先按父分类「{canonical}」使用"
    return canonical, ""


def _visual_fields(profile: dict, category: str, project) -> dict:
    """画面属性 + 改类建议。建议只在"当时就是照这个分类问的"时才给。"""
    suggested = str(profile.get("suggested_category", ""))
    same = str(profile.get("suggested_from", "")) == category
    valid = bool(project and project.is_category(suggested) and suggested != category)
    return {
        "people": str(profile.get("people", "")),
        "roles": str(profile.get("roles", "")),
        "scene_scale": str(profile.get("scene_scale", "")),
        "setting": str(profile.get("setting", "")),
        "action": str(profile.get("action", "")),
        "shot_notes": str(profile.get("shot_notes", "")),
        "suggested_category": suggested if (same and valid) else "",
        "conflict_reason": str(profile.get("conflict_reason", "")) if (same and valid) else "",
    }


def _mtime_iso(path) -> str:
    """老素材没有上传人，就用文件修改时间当"加入素材库时间"。"""
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(
        timespec="seconds")
