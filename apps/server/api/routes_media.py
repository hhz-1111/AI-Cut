"""媒体文件本身：源片上传、原文件流、缩略图、音频波形 peaks。

前端要能播源片、能拖进度条，就得把文件本身吐出去（FileResponse 自带 Range）。
缩略图和波形都按「asset_id + 内容哈希 + mtime + size + 参数」缓存，同一份只算一次；
内容哈希进 key，换文件必然换图。

缩略图另外两层保护：抽图优先用现成的 540p 代理（小文件解码快），响应带 ETag/304
（再次进页只回 304 不回图）。URL 契约不变：前端还是 `?t_sec=&width=&v=`。
"""

import logging
import mimetypes
from shutil import copyfileobj

from fastapi import (APIRouter, File, HTTPException, Query, Request, UploadFile,
                     status)
from fastapi.responses import FileResponse, Response

from ..infra.media import (
    LocalLibrary,
    WAVE_BINS_DEFAULT,
    WAVE_BINS_MAX,
    WAVE_BINS_MIN,
    free_path,
    safe_filename,
    waveform_of,
)
from ..infra.media.preview_proxy import (
    PROFILE_1080P,
    PROFILE_540P,
    PROFILE_720P,
    PROFILES,
    needs_proxy,
    proxy_of,
)
from ..infra.media.proxy_prewarm import request as prewarm_proxy
from ..infra.media.thumb_cache import (NO_CACHE, ensure_thumb, thumb_path,
                                       thumb_source)
from .deps import load_record
from .file_cache import conditional_file_response
from .library_pages import entry_at, find_entry
from .schemas import MediaAssetResponse

router = APIRouter()
LOGGER = logging.getLogger("cut.preview")

SOURCE_FOLDER = "上传"
UPLOAD_FALLBACK = "source.mp4"
THUMB_WIDTH = 320
THUMB_WIDTH_MIN = 80
THUMB_WIDTH_MAX = 640
THUMB_FALLBACK_SEC = 0.5
#: 一次最多查多少条资产版本；前端按 100 个一批请求，防止 URL 过长
VERSIONS_MAX = 200


@router.get("/media/versions", tags=["media"])
def media_versions(request: Request,
                   asset_ids: list[str] = Query(default=[])) -> dict[str, str]:
    """asset_id -> 内容哈希。前端拿它给缩略图 URL 加 `?v=`，换文件不会显示旧封面。"""
    state = request.app.state
    wanted = list(dict.fromkeys(str(item) for item in asset_ids if item))[:VERSIONS_MAX]
    if not wanted:
        return {}
    library = LocalLibrary.scan(state.config.library_dir)
    entries = {entry.asset_id: entry for entry in library.entries()}
    found: dict[str, str] = {}
    for asset_id in wanted:
        entry = entries.get(asset_id) or entries.get(asset_id.lower())
        if entry is not None:
            found[asset_id] = entry.asset_id
    hashes = state.media_index.versions_of(
        entries[entry_id] for entry_id in found.values())
    return {asset_id: hashes[entry_id]
            for asset_id, entry_id in found.items() if entry_id in hashes}


@router.post("/sources/upload", response_model=MediaAssetResponse,
             status_code=status.HTTP_201_CREATED, tags=["media"])
def upload_source(request: Request, file: UploadFile = File(...)) -> MediaAssetResponse:
    """上传源片到 library/上传/，返回旧形状的资产信息（可当 source 用）。"""
    state = request.app.state
    folder = state.config.library_dir / SOURCE_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    target = free_path(folder, safe_filename(file.filename or UPLOAD_FALLBACK))
    with target.open("wb") as out:
        copyfileobj(file.file, out)

    entry = entry_at(state, target)
    info = state.media_index.info_of(entry) if entry is not None else None
    if info is None:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="这个文件不是能用的视频，换一个试试")
    return MediaAssetResponse(
        asset_id=entry.asset_id, filename=entry.filename,
        width=info["width"], height=info["height"], fps=info["fps"],
        frames=info["frames"], duration_sec=round(info["duration_sec"], 2),
        has_audio=info["has_audio"], project=entry.project, category=entry.category,
        is_material=False, content_hash=info["content_hash"])


#: 一个工程里会被预览用到的素材：源片 + 前几个空镜。
#: 不能全量预热：几十个空镜会把 CPU/IO 全占住，用户刚打开工程就卡。
PREWARM_BROLL_LIMIT = 4


def _preview_asset_ids(record) -> list[str]:
    timeline = record.timeline or {}
    ids = [((timeline.get("base") or {}).get("asset_id") or "")]
    for broll in (timeline.get("brolls") or [])[:PREWARM_BROLL_LIMIT]:
        ids.append(((broll.get("asset") or {}).get("asset_id") or ""))
    return [asset_id for asset_id in dict.fromkeys(ids) if asset_id]


@router.post("/projects/{project_id}/proxy/prewarm", tags=["media"])
def prewarm_project_proxies(request: Request, project_id: str,
                            profile: str = Query(default=PROFILE_540P)) -> dict:
    """项目打开后后台预热当前档位代理；1080p 能直通的源不排队。"""
    if profile not in PROFILES:
        raise HTTPException(status_code=422, detail=f"未知的预览档位：{profile}")
    record = load_record(request, project_id)
    state = request.app.state
    queued = 0
    for asset_id in _preview_asset_ids(record):
        try:
            entry = find_entry(state, asset_id)
            info = state.media_index.info_of(entry)
        except (KeyError, FileNotFoundError, HTTPException):
            continue
        if not info:
            continue
        if profile == PROFILE_1080P and not needs_proxy(
                info.get("codec", ""), info.get("pix_fmt", "")):
            continue
        if prewarm_proxy(state.config.workspace_dir, entry.path,
                         info.get("codec", ""), profile,
                         info.get("height")):
            queued += 1
    return {"queued": queued}


@router.get("/media/{asset_id:path}/file", tags=["media"])
def media_file(request: Request, asset_id: str,
               profile: str = Query(default="compat")) -> FileResponse:
    """把视频文件本身吐出去。路径必须落在 library_dir 里（manifest 能写绝对路径）。

    HEVC 源片在 Chromium 里经常只出第一帧，这里返回 H.264 预览代理；
    出片走原文件，不受影响。
    profile=540p 给编辑器预览用：540 高 + 短 GOP，拖时间轴更快；素材详情不传，仍读原片。
    """
    if profile not in PROFILES:
        raise HTTPException(status_code=422, detail=f"未知的预览档位：{profile}")
    state = request.app.state
    entry = find_entry(state, asset_id)
    target = _inside_library(state.config.library_dir, entry.path)
    info = state.media_index.info_of(entry)
    # 1080p 是「原画质」：浏览器能解就直通源文件（0 落盘），解不了才转兼容代理。
    if profile == PROFILE_1080P:
        if info and needs_proxy(info.get("codec", ""), info.get("pix_fmt", "")):
            target = _proxy_of(state, target, info, profile)
            LOGGER.debug("1080p preview: source %s needs compat proxy", entry.path)
        elif info is None:
            LOGGER.debug("1080p preview: no media info for %s, serving source", entry.path)
    else:
        want_proxy = profile in (PROFILE_540P, PROFILE_720P) or bool(
            info and needs_proxy(info.get("codec", ""), info.get("pix_fmt", "")))
        if info and want_proxy:
            target = _proxy_of(state, target, info, profile)
    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(target, media_type=media_type, filename=target.name)


@router.get("/media/{asset_id:path}/thumb", tags=["media"])
def media_thumb(request: Request, asset_id: str,
                t_sec: float = Query(default=1.0, ge=0),
                width: int = Query(default=THUMB_WIDTH, ge=THUMB_WIDTH_MIN,
                                   le=THUMB_WIDTH_MAX)) -> Response:
    """抽一帧当缩略图。t_sec 超出时长就回退到 0.5 秒（片头常常是黑的）。"""
    state = request.app.state
    entry = find_entry(state, asset_id)
    info = state.media_index.info_of(entry)
    if info is None:
        raise HTTPException(status_code=422, detail="读不出这条视频的信息，文件可能坏了")
    seek = _seek_sec(t_sec, float(info.get("duration_sec") or 0.0))
    # 缓存 key 仍按原片算：URL/缓存语义不变，代理在不在只影响这次抽帧快慢
    target = thumb_path(state.config.workspace_dir, entry.path, entry.asset_id,
                        seek, width, str(info.get("content_hash", "")))
    source = thumb_source(state.config.workspace_dir, entry.path,
                          str(info.get("codec", "")), info.get("height"))
    try:
        ensure_thumb(source, target, seek, width)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail="抽不出缩略图，视频文件可能损坏") from exc
    return conditional_file_response(request, target, "image/jpeg", NO_CACHE)


@router.get("/media/{asset_id:path}/waveform", tags=["media"])
def media_waveform(request: Request, asset_id: str,
                   bins: int = Query(default=WAVE_BINS_DEFAULT, ge=WAVE_BINS_MIN,
                                     le=WAVE_BINS_MAX)) -> dict:
    """音频波形 peaks（归一化到 -1..1）。前端按 bins 画一条预览曲线。"""
    state = request.app.state
    entry = find_entry(state, asset_id)
    target = _inside_library(state.config.library_dir, entry.path)
    info = state.media_index.info_of(entry)
    if info is None:
        raise HTTPException(status_code=422, detail="读不出这条视频的信息，文件可能坏了")
    if not info.get("has_audio"):
        raise HTTPException(status_code=422, detail="这条视频没有音轨，画不出波形")
    try:
        return waveform_of(state.config.workspace_dir, target, entry.asset_id, bins)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _proxy_of(state, target, info, profile: str):
    """按档位生成代理；统一把 ffmpeg/参数错翻成 422。"""
    try:
        return proxy_of(state.config.workspace_dir, target, info["codec"],
                        profile=profile, source_height=info.get("height"))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _inside_library(root, path):
    resolved = path.resolve()
    if root.resolve() not in resolved.parents:
        raise HTTPException(status_code=404, detail="素材路径不在素材库范围内，拒绝访问")
    return resolved


def _seek_sec(t_sec: float, duration_sec: float) -> float:
    """抽帧时间点。超出时长（尤其比 1 秒还短的素材）要退到片头附近，不能一步退到 0.5s
    还落在片尾之后 —— 那样 ffmpeg 抽不出帧，缩略图接口 422，时间轴/素材卡就是黑块。"""
    if duration_sec <= 0:
        return THUMB_FALLBACK_SEC
    if 0 <= t_sec < duration_sec:
        return t_sec
    return min(THUMB_FALLBACK_SEC, duration_sec * 0.5)
