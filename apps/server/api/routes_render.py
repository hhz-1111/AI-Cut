"""出片和成片下载接口。

从 routes.py 拆出来：出片现在要接导出设置（文件名/文件夹/角标）和预检，
逻辑比"转发一下"多；塞回工程 CRUD 那个文件会让它既管增删改查又管渲染。

老行为必须保留：**不带 body 的 POST /render 还是"渲到工程目录、不加角标"**，
老前端和测试不受影响。
"""

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse

from ..domain.project import STATUS_DONE, STATUS_FAILED, STATUS_RENDERING
from ..domain.project.models import timeline_fingerprint
from ..domain.render.assets import AssetNotFound, AssetWrongKind
from ..domain.render.rules import TimelineToPlanError
from ..domain.render.service import (
    RenderFailed,
    fps_text,
    render_project,
    render_segment,
)
from ..domain.timeline.segment import SegmentError
from ..domain.timeline import Timeline
from ..infra.project.layout import output_dir as draft_output_dir
from ..infra.render import FFmpegRenderer, TextureOverlayFactory
from ..infra.render.segment_cache import prune_segment_cache
from .deps import load_record, repository_of
from .export_support import (
    ExportSetupError,
    apply_canvas,
    default_filename,
    default_folder,
    deliver_export,
    export_fps_of,
    prepare,
    precheck,
    settings_dict,
)
from .schemas import RenderResponse
from .schemas_export import RenderExportRequest, RenderSegmentRequest

router = APIRouter()

#: 片段渲染算法/拼接方式改了就要升版本，否则旧片段缓存会被当新结果复用。
SEGMENT_CACHE_REVISION = "seg1"

#: 前端会把这两个错误当"参数可改"来处理，给 422；渲染内部错误给 500。
SETUP_ERRORS = (TimelineToPlanError, AssetNotFound, AssetWrongKind, ExportSetupError)


class RenderResponseWithFps(RenderResponse):
    """出片结果 + 成片输出帧率。

    `frames` 是成片**真实**帧数（换了帧率帧数会变、时长不变），`fps` 是成片
    帧率字符串（"25"/"60"/"30000/1001"）。显示时长必须用它除。
    放在这里定义是为了不环 import：`.schemas` 已经 import 了 `.schemas_export`。
    """

    fps: str = ""


@router.post("/projects/{project_id}/render", response_model=RenderResponseWithFps,
             responses={404: {}, 409: {"description": "工程版本变了，别拿旧时间轴出片"},
                        422: {"description": "工程或导出设置有问题，出不了片"}},
             tags=["render"])
def render_project_route(request: Request, project_id: str,
                         body: RenderExportRequest | None = None) -> RenderResponseWithFps:
    """出片。带 body 就是一次导出（可选文件名/文件夹/角标/帧率），不带就是老行为。"""
    record = load_record(request, project_id)
    _check_version(record, body)

    repository = repository_of(request)
    repository.set_status(project_id, STATUS_RENDERING)
    try:
        response = _run_export(request.app.state, record, body)
    except SETUP_ERRORS as exc:
        repository.set_status(project_id, STATUS_FAILED)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RenderFailed as exc:
        repository.set_status(project_id, STATUS_FAILED)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    repository.set_status(project_id, STATUS_DONE)
    return response


@router.post("/projects/{project_id}/render/segment",
             response_model=RenderResponseWithFps,
             responses={404: {}, 409: {"description": "工程版本变了，别拿旧时间轴出片"},
                        422: {"description": "片段范围不合法"}},
             tags=["render"])
def render_segment_route(request: Request, project_id: str,
                         body: RenderSegmentRequest) -> RenderResponseWithFps:
    """只渲 [start_frame, end_frame) 这一段，输出到独立的 work/seg_* 目录。

    不覆盖工程主成片、不记 output 元数据；供“只看这一段”的预览/缓存使用。
    """
    record = load_record(request, project_id)
    _check_version(record, body)
    timeline = Timeline.from_dict(record.timeline)
    project_fps = fps_text(timeline.fps)
    output_dir = _segment_dir(request.app.state, project_id, body.start_frame,
                              body.end_frame)
    cached = _cached_segment(output_dir, record.version, body.start_frame,
                             body.end_frame, project_fps)
    if cached is not None:
        return cached
    try:
        result = render_segment(
            timeline, output_dir, body.start_frame, body.end_frame,
            **_render_kwargs(request.app.state, project_id, request.app.state.renderer))
    except (SegmentError, TimelineToPlanError, AssetNotFound, AssetWrongKind) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RenderFailed as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    _write_segment_meta(output_dir, record.version, body.start_frame, body.end_frame,
                        result)
    prune_segment_cache(request.app.state.config.projects_dir,
                        request.app.state.config.segment_cache_max_mb)
    return RenderResponseWithFps(**result.to_dict())


def _segment_dir(state, project_id: str, start_frame: int, end_frame: int) -> Path:
    return (draft_output_dir(state.config.projects_dir, project_id)
            / "work" / f"seg_{start_frame}_{end_frame}")


def _write_segment_meta(output_dir: Path, version: int, start_frame: int,
                        end_frame: int, result) -> None:
    meta = {
        "revision": SEGMENT_CACHE_REVISION, "version": version,
        "start_frame": start_frame, "end_frame": end_frame,
        "frames": result.frames, "canvas": {"w": result.canvas[0],
                                             "h": result.canvas[1]},
        "fps": result.fps,
    }
    (output_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def _cached_segment(output_dir: Path, version: int, start_frame: int,
                    end_frame: int, fps: str) -> RenderResponseWithFps | None:
    target = output_dir / "output.mp4"
    meta_path = output_dir / "meta.json"
    if not target.is_file() or not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (meta.get("revision") != SEGMENT_CACHE_REVISION
            or meta.get("version") != version
            or meta.get("start_frame") != start_frame
            or meta.get("end_frame") != end_frame
            or meta.get("fps") != fps):
        return None
    return RenderResponseWithFps(
        output=str(target), filename=target.name, frames=int(meta.get("frames") or 0),
        canvas=meta.get("canvas") or {"w": 0, "h": 0},
        elapsed_sec=0.0, size_bytes=target.stat().st_size,
        warnings=["复用上次片段渲染"], fps=fps,
    )


@router.get("/projects/{project_id}/render/segment/file", tags=["render"])
def render_segment_file(request: Request, project_id: str, start_frame: int,
                        end_frame: int) -> FileResponse:
    """下载/播放刚渲出来的片段。"""
    load_record(request, project_id)
    target = (draft_output_dir(request.app.state.config.projects_dir, project_id)
              / "work" / f"seg_{start_frame}_{end_frame}" / "output.mp4")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="这一段还没渲过，请先生成")
    return FileResponse(target, media_type="video/mp4")


def _texture_factory(state, project_id: str):
    """金粉/冰雪的序列帧工厂；本机没导入过贴图就返回 None（退回纯 ASS）。"""
    root = getattr(state, "texture_root", None)
    if not root:
        return None
    workdir = draft_output_dir(state.config.projects_dir, project_id) / "work"
    return TextureOverlayFactory(root, workdir)


def _renderer_of(state, frame_progress):
    """出片 job 要帧进度就用一份带回调的渲染器；同步老接口沿用 app 里那个。"""
    if frame_progress is None:
        return state.renderer
    return FFmpegRenderer(encoder=getattr(state.renderer, "encoder", "h264_nvenc"),
                          on_progress=frame_progress)


def _render_kwargs(state, project_id: str, renderer, output_fps=None) -> dict:
    """整片和分段渲染共用同一套依赖；差别只在传进来的时间轴、输出目录和帧率。"""
    return {
        "library_factory": state.library_factory,
        "probe": state.probe,
        "build_graph": state.build_graph,
        "renderer": renderer,
        "fonts": state.fonts,
        "style_template": state.style_template,
        "animation_catalog": getattr(state, "animation_catalog", None),
        "texture_factory": _texture_factory(state, project_id),
        "huazi_catalog": getattr(state, "huazi_catalog", None),
        "huazi_factory": getattr(state, "huazi_factory", None),
        "huazi_bake_factory": getattr(state, "huazi_bake_factory", None),
        "effect_baker": getattr(state, "effect_baker", None),
        "output_fps": output_fps,
    }


def _check_version(record, body) -> None:
    """带版本号就校验：别人改过时间轴的话不能拿旧画面出一版。"""
    if body is None or body.version is None:
        return
    if body.version != record.version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"工程已经被别处改过（现在是第 {record.version} 版，"
                   f"你手上是第 {body.version} 版），请刷新后再导出")


def _run_export(state, record, body, frame_progress=None) -> RenderResponseWithFps:
    """拼施工单 → 预检 → 渲染 → 交付到导出目录 → 记成片元数据。

    frame_progress（可选）是出片 job 的帧进度回调；不传就是原来的同步行为。
    导出帧率只影响输出端（`-r`），时间轴/字幕/特效不重算。
    """
    timeline = Timeline.from_dict(record.timeline)
    # 默认用工程/源片画布（定案 #7）；导出页显式选了尺寸才覆盖。
    if body is not None:
        timeline = apply_canvas(timeline, body.canvas_w, body.canvas_h)
    export_fps = export_fps_of(timeline, body.fps if body else None)
    export_text = fps_text(export_fps)
    prepared = prepare(state.config, bool(body and body.logo),
                       (body.warning if body else ""), export_text,
                       logo_key=(getattr(body, "logo_key", "") if body else ""))
    problems, notes = precheck(state, timeline, prepared.ids)
    if problems:
        raise ExportSetupError("；".join(problems))

    result = render_project(
        timeline, draft_output_dir(state.config.projects_dir, record.id),
        **_render_kwargs(state, record.id, _renderer_of(state, frame_progress),
                         export_fps),
        overlay_ids=prepared.ids,
        overlay_files=prepared.files,
    )
    return _record_export(state, record, body, result, prepared, notes, export_text)


def _record_export(state, record, body, result, prepared, notes: list[str],
                   export_fps: str) -> RenderResponseWithFps:
    """交付 + 记成片元数据（文件名/文件夹/角标/尺寸/帧率/复用 key）。"""
    export = _deliver(state, result, record, body)
    settings = _settings_of(state, record, body, export, result.canvas, export_fps)
    data = result.to_dict()
    # 用户给成片起了名字，界面和浏览器下载都该看到那个名字；
    # 工程目录里的物理文件仍叫 output.mp4（/output 路由靠它），别混。
    if export is not None:
        data["filename"] = export.filename
    data["warnings"] = list(result.warnings) + notes
    data["render_key"] = prepared.render_key
    data["export"] = export.model_dump() if export is not None else None
    state.repository.set_output(
        record.id, _output_of(result, record.version, prepared, export, settings,
                              data["filename"], timeline_fingerprint(record.timeline)))
    return RenderResponseWithFps(**data)


def _deliver(state, result, record, body):
    """只有用户指定了文件名/文件夹才另存一份。

    预览也会带 body（要角标开关），但不想每次预览都在成片目录里多一个文件，
    所以"只带开关"= 渲到工程目录、不交付。
    """
    if body is None or not (body.filename.strip() or body.folder.strip()):
        return None
    filename = body.filename.strip() or default_filename(record)
    folder = body.folder.strip() or default_folder(state.config, record.id)
    return deliver_export(result.output, folder, filename)


def _settings_of(state, record, body, export, canvas: tuple[int, int],
                 fps: str = "") -> dict:
    """记下这次用的设置，下次打开导出弹窗直接填上（含成片帧率）。"""
    if body is None:
        return {}
    logo_key = getattr(body, "logo_key", "")
    if export is not None:
        return settings_dict(export.filename, export.folder,
                             bool(body.logo), body.warning, canvas, fps,
                             logo_key=logo_key)
    return settings_dict(body.filename, body.folder, bool(body.logo),
                         body.warning, canvas, fps, logo_key=logo_key)


def _output_of(result, version: int, prepared, export, settings: dict,
               display_name: str, timeline_hash: str) -> dict:
    """成片元数据。path 必须保留 —— /output 路由靠它取文件。"""
    data = result.to_dict()
    return {
        "path": result.output.name,
        "version": version,
        # 时间轴内容指纹：版本号 +1 但内容没变时，成片可以直接复用、不用重渲
        "timeline_hash": timeline_hash,
        "filename": display_name,
        "frames": data["frames"],
        "fps": data["fps"],
        "canvas": data["canvas"],
        "elapsed_sec": data["elapsed_sec"],
        "size_bytes": data["size_bytes"],
        "warnings": data["warnings"],
        "render_key": prepared.render_key,
        "settings": settings,
        "export": export.model_dump() if export is not None else None,
    }


@router.get("/projects/{project_id}/output", tags=["render"])
def get_output(request: Request, project_id: str) -> FileResponse:
    """把成片文件本身吐出来（前端要能播）。

    没有 Range 支持的话播放器拖不动进度条 —— 这里用 FileResponse，
    它自己会处理。
    """
    record = load_record(request, project_id)
    filename = str((record.output or {}).get("path") or "")
    target = _safe_file(draft_output_dir(request.app.state.config.projects_dir, project_id),
                        filename)

    return FileResponse(target, media_type="video/mp4", filename=target.name,
                        headers={"Cache-Control": "no-store"})


def _safe_file(folder, filename: str):
    """成片文件必须待在自己的输出目录里。

    filename 是从工程记录里读的，理论上由我们写，但记录文件是磁盘上的普通
    JSON —— 手改一下就能让接口吐出别的文件。所以这里再夹一道。
    """
    if not filename:
        raise HTTPException(status_code=404, detail="这个工程还没出过片")

    target = (folder / filename).resolve()
    if not target.is_file() or folder.resolve() not in target.parents:
        raise HTTPException(status_code=404, detail=f"成片文件不在了：{filename}")
    return target
