"""音频库接口：按「音乐 / 音效」列出素材库里的音频资产，并给出试听地址。

音频不是空镜素材：它不参与配镜、不出现在素材库空镜列表里，所以单开一个窄接口，
字段只给前端音乐库 tab 要用的那几样（时长、分类、试听 URL）。

试听不套 `/api/media/{asset_id}/file`：那条路是视频预览代理的入口，音频会被当成
"浏览器解不了的编码"去转码，直接报错。这里 FileResponse 自带 Range，`<audio>` 能拖进度。
URL 由后端直接拼好返回（和暂存缩略图一个做法），前端拿到塞给 `<audio src>` 就行。
"""

import mimetypes
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from ..domain.timeline.timecode import parse_fps, sec_to_frame
from ..infra.media import (
    WAVE_BINS_DEFAULT,
    WAVE_BINS_MAX,
    WAVE_BINS_MIN,
    LocalLibrary,
    waveform_of,
)
from .library_pages import find_entry

router = APIRouter()

#: 音频库的目录约定：library/音乐库/<分类>/。和 stage_support 的落点必须是同一个。
AUDIO_PROJECT = "音乐库"
CATEGORIES = {"音乐": "music", "音效": "sfx"}
#: 用户习惯把 mp3 直接拖到 library/音乐库 根下，不一定会先建子目录 —— 根目录按文件名判断。
SFX_HINTS = ("音效", "sfx", "sound", "effect", "拟音")


@router.get("/audio", tags=["audio"])
def list_audio(request: Request, fps: str = Query(default="30"),
               category: str = Query(default="")) -> dict:
    """按分类列音频资产。category 不传 = 两类都给。"""
    state = request.app.state
    wanted = _category_of(category)
    frame_rate = _fps_of(fps)

    items = []
    for entry in LocalLibrary.scan(state.config.library_dir).entries():
        kind = _kind_of(entry)
        if kind is None or (wanted and kind != wanted):
            continue
        info = state.media_index.info_of(entry)
        if info is None or info.get("has_video"):
            continue
        items.append(_item(entry, info, frame_rate, kind))
    return {"items": items}


@router.get("/audio/{asset_id:path}/file", tags=["audio"])
def audio_file(request: Request, asset_id: str) -> FileResponse:
    """试听：把音频文件本身吐出去（Range 由 FileResponse 处理，能拖进度条）。"""
    entry = find_entry(request.app.state, asset_id)
    if _kind_of(entry) is None:
        raise HTTPException(status_code=404, detail="这条不是音乐库里的音频")
    media_type = mimetypes.guess_type(entry.filename)[0] or "audio/mpeg"
    return FileResponse(entry.path, media_type=media_type, filename=entry.filename)


@router.get("/audio/{asset_id:path}/waveform", tags=["audio"])
def audio_waveform(request: Request, asset_id: str,
                   bins: int = Query(default=WAVE_BINS_DEFAULT)) -> dict:
    """音频波形 peaks（-1..1），返回结构和 /api/media/{id}/waveform 完全一致。

    不能直接走 media 那条波形路由：它是视频预览代理的入口，音乐库资产会被判 404。
    解码/缓存都复用 infra.media.waveform，不在接口层另写一份。
    """
    state = request.app.state
    entry = find_entry(state, asset_id)
    if _kind_of(entry) is None:
        raise HTTPException(status_code=404, detail="这条不是音乐库里的音频")
    _check_bins(bins)
    try:
        return waveform_of(state.config.workspace_dir, entry.path, entry.asset_id, bins)
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _check_bins(bins: int) -> None:
    if WAVE_BINS_MIN <= bins <= WAVE_BINS_MAX:
        return
    raise HTTPException(
        status_code=422,
        detail=f"波形精度 bins 要在 {WAVE_BINS_MIN}~{WAVE_BINS_MAX} 之间，收到 {bins}")


def _kind_of(entry) -> str | None:
    """这条素材是音乐还是音效；不是音乐库的音频就返回 None。

    分类目录优先（音乐/音效）；直接丢在音乐库根下的按文件名判断：带「音效 / sfx / sound /
    effect / 拟音」算音效，其余算音乐。别的子目录不认，免得把乱七八糟的目录混进音乐库。
    """
    if entry.project != AUDIO_PROJECT:
        return None
    if entry.category in CATEGORIES:
        return CATEGORIES[entry.category]
    if entry.category:
        return None
    name = str(entry.filename).lower()
    return "sfx" if any(hint in name for hint in SFX_HINTS) else "music"


def _item(entry, info: dict, fps, kind: str) -> dict:
    duration_sec = float(info.get("duration_sec") or 0.0)
    return {
        "asset_id": entry.asset_id,
        "filename": entry.filename,
        "title": Path(entry.filename).stem,
        "category": kind,
        "tags": [],
        "duration_sec": round(duration_sec, 2),
        "duration_frames": sec_to_frame(duration_sec, fps),
        "url": _url_of(entry.asset_id),
    }


def _url_of(asset_id: str) -> str:
    """asset_id 是带斜杠的相对路径，按段编码，别把斜杠也编了。"""
    return f"/api/audio/{'/'.join(quote(part, safe='') for part in asset_id.split('/'))}/file"


def _category_of(category: str) -> str:
    if category in ("", *CATEGORIES.values()):
        return category
    raise HTTPException(status_code=422, detail=f"音频分类只有 music / sfx，收到「{category}」")


def _fps_of(fps: str):
    try:
        return parse_fps(fps)
    except (ValueError, ZeroDivisionError) as exc:
        raise HTTPException(status_code=422, detail=f"看不懂这个帧率：{fps}") from exc
