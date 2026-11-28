"""草稿清单 manifest.json：这个工程用了哪些源片/素材/缓存，成片是哪一版。

为什么要有它（2026-11-07 用户选的方案 C）：
  · 想知道"删掉这个工程到底会释放哪些缓存"、"这个工程依赖哪些素材"；
  · 删工程时按引用做精确清理，而不是把大家共用的缓存一起删掉；
  · 缓存回收（GC）靠它判断"还有没有工程在用这个对象"。

清单只记录**引用**，不复制缓存内容：分析缓存仍然全局共享、内容寻址，同一素材/同一条
片子跨工程只算一次。工程本体（时间轴）还是 project.json，manifest 是它的附属索引。
"""

import json
from pathlib import Path
from .json_io import write_json_atomic

from ...domain.project.models import timeline_fingerprint, now_iso
from .layout import manifest_file

SCHEMA = 1

#: 写进 manifest 的成片字段（别的字段前端/接口用，清单只要这几个）
OUTPUT_FIELDS = ("path", "version", "filename", "timeline_hash", "render_key", "frames")


def load(projects_dir, project_id: str) -> dict | None:
    target = manifest_file(projects_dir, project_id)
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    if str(data.get("project_id", "")) != project_id:
        return None
    return data


def exists(projects_dir, project_id: str) -> bool:
    """清单文件在不在（不读内容）：给"老工程第一次保存要补清单"用。"""
    return manifest_file(projects_dir, project_id).is_file()


def sync(projects_dir, record) -> dict:
    """工程本体写盘后调：把标题/版本/时间轴指纹/源片/素材/成片信息刷进清单。

    `record` 是 domain 的 ProjectRecord（infra 只读它的字段）。已有的缓存引用保留。
    """
    data = load(projects_dir, record.id) or {
        "schema": SCHEMA,
        "project_id": record.id,
        "created_at": record.created_at,
        "caches": {},
    }
    timeline = record.timeline or {}
    data.update({
        "title": record.title,
        "version": record.version,
        "status": record.status,
        "updated_at": record.updated_at,
        "timeline_hash": timeline_fingerprint(timeline),
        "source": _source_of(timeline),
        "materials": _materials_of(timeline),
        "output": _output_of(record.output),
        "manifest_updated_at": now_iso(),
    })
    _write(projects_dir, record.id, data)
    return data


def record_analysis(projects_dir, project_id: str, *, plan_key: str,
                    detection_key: str = "", files: list[str] | None = None,
                    source_hash: str = "") -> None:
    """分析跑完（或命中缓存）后调：记下这次用了哪些缓存对象，供 GC/删除清理。

    工程在分析途中被删掉时直接不写：不能给已经删掉的工程重新造出一个草稿文件夹。
    """
    from .layout import project_file

    if not project_file(projects_dir, project_id).is_file():
        return
    data = load(projects_dir, project_id) or {
        "schema": SCHEMA, "project_id": project_id,
        "created_at": now_iso(), "caches": {},
    }
    cache_files = [str(item) for item in (files or []) if item]
    data["caches"] = {
        "plan_key": plan_key,
        "detection_key": detection_key,
        "files": sorted(set(cache_files)),
    }
    if source_hash:
        source = data.get("source") or {}
        source["content_hash"] = str(source_hash)
        data["source"] = source
    data["manifest_updated_at"] = now_iso()
    _write(projects_dir, project_id, data)


def cache_files(data: dict | None) -> list[str]:
    """清单里记录的缓存对象（相对 workspace 的路径）。"""
    if not data:
        return []
    files = ((data.get("caches") or {}).get("files")) or []
    return [str(item) for item in files]


def referenced_files(projects_dir) -> set[str]:
    """扫所有草稿的清单，收集还被引用的缓存对象。"""
    referenced: set[str] = set()
    root = Path(projects_dir)
    if not root.is_dir():
        return referenced
    for target in root.glob("*/manifest.json"):
        data = load(root, target.parent.name)
        referenced.update(cache_files(data))
    return referenced


def ensure_all(projects_dir) -> list[str]:
    """给还没有清单的老工程补一份（只读 project.json，不碰时间轴）。"""
    from ...domain.project.models import ProjectRecord
    from .layout import project_file

    created: list[str] = []
    root = Path(projects_dir)
    if not root.is_dir():
        return created
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or load(root, folder.name) is not None:
            continue
        project_path = project_file(root, folder.name)
        if not project_path.is_file():
            continue
        try:
            record = ProjectRecord.from_dict(
                json.loads(project_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        sync(root, record)
        created.append(record.id)
    return created


def _source_of(timeline: dict) -> dict:
    asset_id = str((timeline.get("base") or {}).get("asset_id", ""))
    return {"asset_id": asset_id}


def _materials_of(timeline: dict) -> list[dict]:
    asset_ids: list[str] = []
    for broll in timeline.get("brolls") or []:
        asset_id = str((broll.get("asset") or {}).get("asset_id", ""))
        if asset_id and asset_id not in asset_ids:
            asset_ids.append(asset_id)
    return [{"asset_id": asset_id} for asset_id in asset_ids]


def _output_of(output: dict) -> dict:
    if not output:
        return {}
    return {key: output[key] for key in OUTPUT_FIELDS if key in output}


def _write(projects_dir, project_id: str, data: dict) -> None:
    write_json_atomic(manifest_file(projects_dir, project_id), data)
