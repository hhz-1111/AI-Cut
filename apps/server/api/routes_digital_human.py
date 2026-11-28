"""数字人成片接口：形象、Fish 音色、音频草稿、飞影生成/轮询。"""

import mimetypes
from typing import Literal

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .digital_human_service import to_http_error

router = APIRouter()


class TaskCreate(BaseModel):
    title: str = Field(default="数字人成片", max_length=20)
    mode: Literal["text", "audio"] = "text"
    avatar_id: str = ""
    avatar_title: str = ""
    voice_source: Literal["hifly", "fish"] = "hifly"
    hifly_voice_id: str = ""
    hifly_voice_title: str = ""
    fish_voice_id: str = ""
    fish_voice_title: str = ""
    text: str = ""


class AudioParams(BaseModel):
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    volume: float = Field(default=0.0, ge=-20.0, le=20.0)


class RenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=20)


class ScriptUpdate(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    fish_voice_id: str = ""
    fish_voice_title: str = ""


def _service(request: Request):
    return request.app.state.digital_human


@router.get("/digital-human/avatars", tags=["digital-human"])
def list_avatars(request: Request):
    try:
        return {"items": _service(request).list_avatars()}
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.get("/digital-human/avatars/{avatar_id}/cover", tags=["digital-human"])
def avatar_cover(request: Request, avatar_id: str):
    try:
        path = _service(request).cover_file(avatar_id)
    except Exception as exc:
        raise to_http_error(exc) from exc
    return FileResponse(path, media_type="image/jpeg", filename="cover.jpg")


@router.get("/digital-human/hifly/voices", tags=["digital-human"])
def list_hifly_voices(request: Request):
    try:
        return {"items": _service(request).list_hifly_voices()}
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.get("/digital-human/fish/voices", tags=["digital-human"])
def list_fish_voices(request: Request, refresh: bool = False):
    try:
        return _service(request).list_fish_voices(refresh=refresh)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.get("/digital-human/fish/voices/{voice_id}/sample", tags=["digital-human"])
def fish_sample(request: Request, voice_id: str):
    try:
        path = _service(request).fish_sample(voice_id)
    except Exception as exc:
        raise to_http_error(exc) from exc
    return FileResponse(path, media_type="audio/mpeg", filename="sample.mp3")


@router.delete("/digital-human/fish/voices/{voice_id}", tags=["digital-human"])
def forget_voice(request: Request, voice_id: str):
    """只从 Cut 列表移除，不调 Fish 删除接口、不删本地音频。"""
    try:
        _service(request).forget_voice(voice_id)
    except Exception as exc:
        raise to_http_error(exc) from exc
    return {"forgotten": True}


@router.get("/digital-human/tasks", tags=["digital-human"])
def list_tasks(request: Request):
    return {"items": _service(request).list_tasks()}


@router.post("/digital-human/tasks", tags=["digital-human"])
def create_task(request: Request, body: TaskCreate):
    try:
        task = _service(request).create_task(
            body.title, body.mode, avatar_id=body.avatar_id,
            avatar_title=body.avatar_title, voice_source=body.voice_source,
            hifly_voice_id=body.hifly_voice_id,
            hifly_voice_title=body.hifly_voice_title,
            fish_voice_id=body.fish_voice_id,
            fish_voice_title=body.fish_voice_title, text=body.text)
    except Exception as exc:
        raise to_http_error(exc) from exc
    return task


@router.post("/digital-human/import-video", tags=["digital-human"])
async def import_video(request: Request,
                       file: UploadFile = File(...),
                       title: str = Form("导入数字人视频")):
    try:
        data = await file.read()
        task = _service(request).import_video_task(data, file.filename or "", title)
    except Exception as exc:
        raise to_http_error(exc) from exc
    return task


@router.patch("/digital-human/tasks/{task_id}", tags=["digital-human"])
def rename_task(request: Request, task_id: str, body: RenameBody):
    try:
        return _service(request).rename_task(task_id, body.title)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.patch("/digital-human/tasks/{task_id}/script", tags=["digital-human"])
def update_script(request: Request, task_id: str, body: ScriptUpdate):
    try:
        return _service(request).update_script(
            task_id, body.text, body.fish_voice_id, body.fish_voice_title)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.post("/digital-human/tasks/{task_id}/duplicate", tags=["digital-human"])
def duplicate_task(request: Request, task_id: str):
    try:
        return _service(request).duplicate_task(task_id)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.get("/digital-human/tasks/{task_id}", tags=["digital-human"])
def get_task(request: Request, task_id: str):
    try:
        return _service(request).get_task(task_id)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.delete("/digital-human/tasks/{task_id}", tags=["digital-human"])
def delete_task(request: Request, task_id: str):
    try:
        _service(request).delete_task(task_id)
    except Exception as exc:
        raise to_http_error(exc) from exc
    return {"deleted": True}


@router.post("/digital-human/tasks/{task_id}/audio", tags=["digital-human"])
def generate_audio(request: Request, task_id: str, body: AudioParams):
    try:
        return _service(request).generate_audio(task_id, body.speed, body.volume)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.post("/digital-human/tasks/{task_id}/audio/upload", tags=["digital-human"])
async def upload_audio(request: Request, task_id: str,
                       file: UploadFile = File(...)):
    """音频驱动：上传已有音频（mp3/m4a/wav，5–120 秒），返回更新后的任务。"""
    try:
        data = await file.read()
        task = _service(request).upload_audio(task_id, data, file.filename or "")
    except Exception as exc:
        raise to_http_error(exc) from exc
    return task


@router.post("/digital-human/tasks/{task_id}/audio/approve", tags=["digital-human"])
def approve_audio(request: Request, task_id: str):
    try:
        return _service(request).approve_audio(task_id)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.post("/digital-human/tasks/{task_id}/generate", tags=["digital-human"])
def generate_video(request: Request, task_id: str):
    try:
        return _service(request).generate_video(task_id)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.post("/digital-human/tasks/{task_id}/poll", tags=["digital-human"])
def poll_video(request: Request, task_id: str):
    try:
        return _service(request).poll_video(task_id)
    except Exception as exc:
        raise to_http_error(exc) from exc


@router.get("/digital-human/tasks/{task_id}/video", tags=["digital-human"])
def video_file(request: Request, task_id: str):
    try:
        path = _service(request).video_file(task_id)
    except Exception as exc:
        raise to_http_error(exc) from exc
    return FileResponse(path, media_type="video/mp4", filename="source.mp4")


@router.get("/digital-human/tasks/{task_id}/audio", tags=["digital-human"])
def audio_file(request: Request, task_id: str,
               variant: Literal["active", "original", "breath"] = "active"):
    try:
        if variant == "active":
            path = _service(request).audio_file(task_id)
        else:
            path = request.app.state.digital_human_breath.audio_path(task_id, variant)
    except Exception as exc:
        raise to_http_error(exc) from exc
    media_type = mimetypes.guess_type(str(path))[0] or "audio/mpeg"
    return FileResponse(path, media_type=media_type,
                        filename=f"{variant}{path.suffix or '.mp3'}")
