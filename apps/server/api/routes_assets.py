"""素材库接口：源片 / 空镜 / 素材画像。

源片和空镜分开：空镜可能有上百条，每条都 ffprobe，全塞进选源片下拉会卡。
画像也走后台任务：第一次读懂 73 组素材要十几分钟，不能挂 HTTP。
"""

from dataclasses import replace

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import Response

from ..domain.render.assets import AssetNotFound
from ..domain.video.project import is_material
from ..infra.media import LocalLibrary, describe_assets
from ..infra.media.thumb_cache import (NO_CACHE, ensure_thumb, thumb_path,
                                       thumb_source)
from ..infra.video import reuse
from ..infra.video.materials import load_cache, profile_library
from .file_cache import conditional_file_response
from .library_pages import find_entry
from .material_profile import profile_cache_path
from .schemas import MatchJobResponse, MediaAssetResponse

router = APIRouter()


@router.get("/assets", response_model=list[MediaAssetResponse], tags=["assets"])
def list_assets(request: Request) -> list[MediaAssetResponse]:
    """能当源片用的视频（项目根下、库根、非空镜目录）。"""
    config = request.app.state.config
    assets = describe_assets(config.library_dir, config.projects)
    return [MediaAssetResponse(**asset.to_dict()) for asset in assets]


@router.get("/materials", response_model=list[MediaAssetResponse], tags=["assets"])
def list_materials(request: Request,
                   project: str = Query(default=""),
                   category: str = Query(default=""),
                   exclude: str = Query(default="")) -> list[MediaAssetResponse]:
    """空镜素材，带分类短名、画像状态、跨片使用标记。可按项目和分类过滤。

    exclude 传当前源片 asset_id：别的片子用过的素材标 `used_elsewhere=true`，
    手动换的时候能提醒用户"这条会跟别的片子重复"。
    """
    config = request.app.state.config
    assets = describe_assets(config.library_dir, config.projects, materials_only=True,
                             project=project, category=category)
    cache = load_cache(_profile_path(config))
    avoid = reuse.avoid_for(exclude, reuse.load_history(
        config.workspace_dir / "reuse_history.json"))
    return [MediaAssetResponse(**replace(
        asset, profiled=asset.content_hash in cache,
        used_elsewhere=asset.content_hash in avoid).to_dict())
            for asset in assets]


@router.get("/materials/{asset_id:path}/thumb", tags=["assets"])
def material_thumb(request: Request, asset_id: str) -> Response:
    """抽一帧当候选缩略图，缓存到 workspace/thumbs/。"""
    state = request.app.state
    config = state.config
    try:
        entry = LocalLibrary.scan(config.library_dir).entry_of(asset_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=f"素材 {asset_id} 找不到") from exc
    if not is_material(entry.project, entry.category, config.projects):
        raise HTTPException(status_code=422, detail="这不是空镜分类里的素材")
    target = thumb_path(config.workspace_dir, entry.path, entry.asset_id, 1.0, 320)
    info = state.media_index.info_of(entry)
    source = thumb_source(config.workspace_dir, entry.path,
                          str((info or {}).get("codec", "")),
                          (info or {}).get("height"))
    try:
        ensure_thumb(source, target, 1.0, 320)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail="抽不出缩略图，素材可能损坏") from exc
    return conditional_file_response(request, target, "image/jpeg", NO_CACHE)


@router.get("/project-catalog", tags=["assets"])
def project_catalog(request: Request) -> list[dict]:
    """项目目录：前端手动指定项目/分类时用。"""
    catalog = request.app.state.config.projects
    return [{"id": project.id, "teacher": project.teacher,
             "categories": [{"name": item.name, "short": item.label}
                            for item in project.categories]}
            for project in catalog.projects]


@router.post("/materials/profile", response_model=MatchJobResponse,
             status_code=status.HTTP_202_ACCEPTED,
             responses={422: {}}, tags=["assets"])
def profile_materials(request: Request) -> MatchJobResponse:
    """提交"读懂素材"任务：只给还没画像的素材调模型，已有画像按内容哈希复用。"""
    state = request.app.state
    _require_vision_key(state)
    job = state.jobs.submit(
        "materials", lambda progress: _run_profile(state, progress))
    return MatchJobResponse(job_id=job.id, status=job.status)


@router.get("/materials/profile-status", tags=["assets"])
def profile_status(request: Request,
                   asset_ids: list[str] = Query(default=[])) -> dict[str, dict]:
    """上传后读画面的进度：running / failed / done / idle。

    前端上传完就轮询它 —— 以前只有"上传成功"，用户不知道后面还有十几秒在等模型，
    看着像卡住。详见 api/material_profile.py。
    """
    state = request.app.state
    return state.profiler.statuses(_entries_of(state, asset_ids))


@router.post("/materials/{asset_id:path}/profile", tags=["assets"])
def profile_material(request: Request, asset_id: str) -> dict:
    """手动重读一条素材的画面。自动读失败时用这个兜底。"""
    state = request.app.state
    _require_vision_key(state)
    entry = find_entry(state, asset_id)
    queued = state.profiler.submit([entry])
    return {"asset_id": asset_id, "queued": bool(queued),
            "status": state.profiler.statuses([entry])[asset_id]}


def _require_vision_key(state) -> None:
    if not state.config.has_vision_key():
        raise HTTPException(status_code=422,
                            detail="没有配多模态模型的 key，没法读懂素材")


def _entries_of(state, asset_ids: list[str]) -> list:
    """按 id 找素材；已经不存在（轮询中被删了）的跳过，别让整个查询报错。"""
    library = LocalLibrary.scan(state.config.library_dir)
    entries = []
    for asset_id in asset_ids:
        try:
            entries.append(library.entry_of(asset_id))
        except AssetNotFound:
            continue
    return entries


def _run_profile(state, progress) -> dict:
    config = state.config
    library = state.library_factory([])
    entries = [entry for entry in library.entries()
               if is_material(entry.project, entry.category, config.projects)]
    if not entries:
        raise ValueError("素材库里还没有空镜素材，先把视频放进 library/<项目>/<分类>/")
    progress(1, f"扫描到 {len(entries)} 条素材（同内容只读一次）…")
    run = profile_library(
        entries, _profile_path(config), key=config.vision_api_key,
        catalog=config.projects,
        on_progress=lambda done, total: progress(
            2 + int(96 * done / max(total, 1)), f"读懂素材 {done}/{total}"))
    return {"entries": len(entries), "profiles": len(run.profiles),
            "asked": run.asked, "skipped": run.skipped}


def _profile_path(config):
    return profile_cache_path(config)
