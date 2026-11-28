"""手动编辑器的字幕接口：断句重排（只算不存）+ SRT 导入/导出 + 重建/量样式。

为什么会有一个"只算不存"的重排接口：前端点「断句重排」只是改草稿，用户还要继续编辑
（改字、调时间），最后才统一保存。如果这里直接写时间轴，用户的未保存改动会被冲掉。
导入 SRT 则相反：用户就是要用新的准确字幕整体替换 OCR 结果，所以直接写。

规则在 `domain/video/subtitle_reflow.py`（重排）、`domain/video/subtitle_srt.py`（SRT）。
"""

import re
from fractions import Fraction
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from ..domain.render.subtitle_visibility import visible_raw_lines
from ..domain.timeline import Timeline
from ..domain.timeline.timecode import parse_fps
from ..domain.video.subtitle_reflow import reflow_lines
from ..domain.video.subtitle_srt import cues_to_lines, lines_to_srt, parse_srt
from . import apply_flow, apply_subtitles, apply_support, preview_subtitles
from .preview_effects import PREVIEW_QUALITIES
from .schemas_preview import PreviewSubtitlesRequest, PreviewSubtitlesResponse
from .schemas_reflow import ReflowRequest, ReflowResponse
from .schemas_srt import (
    ImportSrtRequest,
    ImportSrtResponse,
    MeasureStyleRequest,
    MeasureStyleResponse,
    RebuildSubtitlesRequest,
    RebuildSubtitlesResponse,
)
from .subtitle_detect import (
    DetectSubtitlesRequest,
    DetectSubtitlesResponse,
    SubtitleDetectError,
    detect_subtitles,
)

router = APIRouter()


@router.post("/subtitles/preview.ass", response_model=PreviewSubtitlesResponse,
             responses={422: {"description": "帧率/画布不合法"}}, tags=["subtitles"])
def preview_ass(request: Request, body: PreviewSubtitlesRequest,
                gl: bool = False, quality: int = Query(default=540)) -> PreviewSubtitlesResponse:
    """按编辑器里的草稿字幕生成 ASS 文本（只算不存，给 JASSUB 预览用）。

    收的是未保存草稿，所以拖样式/改动画时预览能马上跟上，不用等自动保存。
    `?gl=1` 是 opt-in：给 snow 行额外返回 WebGL 材质材料地址；不带参数时行为和以前完全一样。
    `?quality=540|720|1080` 是预览画质：只影响整行特效烘焙画布，默认 540。
    """
    if quality not in PREVIEW_QUALITIES:
        raise HTTPException(status_code=422,
                            detail=f"预览画质只支持 540/720/1080，收到：{quality}")
    return PreviewSubtitlesResponse(
        **preview_subtitles.preview_ass(request.app.state, body, gl=gl,
                                        quality=quality))


@router.get("/subtitles/effect/gl/{key}/scalars.json", tags=["subtitles"])
def effect_gl_scalars(key: str, request: Request) -> FileResponse:
    """GL 材质的每帧标量（Python 用生产函数算好的 `SnowParams` 数组）。"""
    return _gl_file(request, key, "scalars.json", "application/json")


@router.get("/subtitles/effect/gl/{key}/particle/{index}.png", tags=["subtitles"])
def effect_gl_particle_frame(key: str, index: str, request: Request) -> FileResponse:
    """GL 材质的雪花粒子层：整画布、直通 alpha（和出片同一次 `snow_sprites` 调用）。"""
    if not index.isdigit():
        raise HTTPException(status_code=404, detail=f"帧号不对：{index}")
    return _gl_file(request, key, f"particle_{int(index):04d}.png", "image/png")


@router.get("/subtitles/effect/gl/{key}/{index}.png", tags=["subtitles"])
def effect_gl_text_frame(key: str, index: str, request: Request) -> FileResponse:
    """GL 材质的文字层图：ROI 裁剪、直通 alpha（前端当纹理上传）。

    `index` 收字符串再自己校验：用 int 路径参数时，`not-a-key` 这种 key 会在
    int 转换上先撞 422，拿不到"key 不认识"的 404 人话。
    """
    if not index.isdigit():
        raise HTTPException(status_code=404, detail=f"帧号不对：{index}")
    return _gl_file(request, key, f"text_{int(index):04d}.png", "image/png")


def _gl_file(request: Request, key: str, name: str, media_type: str) -> FileResponse:
    """GL 材料文件都在 `cache/effect/<key>/gl/`；缓存里没有就 404 让前端回退 2D。"""
    if not re.fullmatch(r"[0-9a-f]{16}", key):
        raise HTTPException(status_code=404, detail=f"没有这份 GL 材质（key 不认识）：{key}")
    root = getattr(getattr(request.app.state, "config", None), "effect_cache_dir", None)
    if root is None:
        raise HTTPException(status_code=404, detail="这台机器没有配整行特效缓存目录")
    path = root / key / "gl" / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="GL 材质还没生成，刷新一下预览再试")
    return FileResponse(path, media_type=media_type,
                        headers={"Cache-Control": "private, max-age=86400"})


@router.get("/subtitles/huazi/gl/{key}/motions.json", tags=["subtitles"])
def huazi_gl_motions(key: str, request: Request) -> FileResponse:
    """动画花字的 GL 材料：每帧绘制顺序的 quad 列表 + 字图清单。"""
    if not re.fullmatch(r"[0-9a-f]{16}", key):
        raise HTTPException(status_code=404, detail=f"没有这份花字动画材质（key 不认识）：{key}")
    factory = getattr(request.app.state, "huazi_factory", None)
    if factory is None:
        raise HTTPException(status_code=404, detail="这台机器没有启用花字")
    folder = getattr(factory, "cache_dir", None)
    path = (folder / "gl" / key / "motions.json") if folder else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="花字动画材质还没生成，刷新一下预览再试")
    return FileResponse(path, media_type="application/json",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.get("/subtitles/huazi/char/{name}", tags=["subtitles"])
def huazi_char_image(name: str, request: Request) -> FileResponse:
    """逐字花字的小图（GL 材料引用；文件名是 char 工厂的缓存名，不复制新文件）。"""
    if not re.fullmatch(r"[0-9a-f]{16}-l\d+\.png", name):
        raise HTTPException(status_code=404, detail=f"字图编号不对：{name}")
    factory = getattr(request.app.state, "huazi_factory", None)
    if factory is None:
        raise HTTPException(status_code=404, detail="这台机器没有启用花字")
    folder = getattr(factory, "cache_dir", None)
    path = (folder / "chars" / name) if folder else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="这张字图还没生成，刷新一下预览再试")
    return FileResponse(path, media_type="image/png",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.get("/subtitles/huazi/{key}.png", tags=["subtitles"])
def huazi_image(request: Request, key: str) -> FileResponse:
    """花字预览图（整画布透明 PNG）。缓存里没有就 404，让前端退回 ASS 文字。"""
    state = request.app.state
    factory = getattr(state, "huazi_factory", None)
    config = getattr(state, "config", None)
    if factory is None or config is None:
        raise HTTPException(status_code=404, detail="这台机器没有启用花字")
    if not re.fullmatch(r"[0-9a-f]{16}", key):
        raise HTTPException(status_code=404, detail=f"花字图编号不对：{key}")
    path = config.huazi_cache_dir / f"{key}.png"
    if not path.is_file():
        raise HTTPException(status_code=404,
                            detail="这张花字图还没生成，刷新一下预览再试")
    return FileResponse(path, media_type="image/png")


@router.get("/subtitles/huazi/frames/{key}/still.png", tags=["subtitles"])
def huazi_anim_still(request: Request, key: str) -> FileResponse:
    """带动画的花字：动画播完后的定格帧。"""
    return _baked_file(request, key, "still.png")


@router.get("/subtitles/huazi/frames/{key}/{index}.png", tags=["subtitles"])
def huazi_anim_frame(request: Request, key: str, index: int) -> FileResponse:
    """带动画的花字：动画段的烘焙帧。"""
    return _baked_file(request, key, f"frames/frame_{index:04d}.png")


def _baked_file(request: Request, key: str, relative: str) -> FileResponse:
    state = request.app.state
    maker = getattr(state, "huazi_bake_factory", None)
    if maker is None:
        raise HTTPException(status_code=404, detail="这台机器没有启用花字动画")
    if not re.fullmatch(r"[0-9a-f]{16}", key):
        raise HTTPException(status_code=404, detail=f"花字动画编号不对：{key}")
    path = maker(Fraction(30)).dir_of(key) / relative
    if not path.is_file():
        raise HTTPException(status_code=404, detail="这帧还没生成，刷新一下预览再试")
    return FileResponse(path, media_type="image/png")


@router.get("/subtitles/texture/{name}/{index}", tags=["subtitles"])
def texture_frame(request: Request, name: str, index: int) -> FileResponse:
    """剪映粒子序列帧（本机素材，供编辑器预览用）。名字必须是预设表里注册过的。"""
    catalog = getattr(request.app.state, "animation_catalog", None)
    root = getattr(request.app.state, "texture_root", None)
    texture = None
    for preset in (catalog.presets if catalog else []):
        if preset.texture is not None and preset.texture.name == name:
            texture = preset.texture
            break
    if texture is None or root is None:
        raise HTTPException(status_code=404, detail=f"没有这个粒子贴图：{name}")
    if not 0 <= index < texture.frames:
        raise HTTPException(status_code=404,
                            detail=f"粒子贴图「{name}」只有 {texture.frames} 帧，要不到第 {index} 帧")
    path = root / name / (texture.pattern % index)
    if not path.is_file():
        raise HTTPException(status_code=404,
                            detail=f"粒子贴图「{name}」没导入（先跑 scripts/import_cut_textures.py）")
    return FileResponse(path, media_type="image/png")


@router.post("/projects/{project_id}/subtitles/reflow",
             response_model=ReflowResponse, responses={404: {}, 422: {}},
             tags=["subtitles"])
def reflow_subtitles(request: Request, project_id: str,
                     body: ReflowRequest) -> ReflowResponse:
    """把字幕行按上屏宽度重排（拆长句）。只返回结果，不改时间轴。"""
    state = request.app.state
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    fps = _fps_of(body.fps, timeline.fps)

    lines, changed = reflow_lines([line.model_dump() for line in body.lines],
                                  fps, body.word_cuts)
    return ReflowResponse(lines=lines, changed=changed)


def _fps_of(raw, fallback):
    """请求给了 fps 就用它，没给用工程帧率；给错 422 说人话。"""
    if raw is None or raw == "":
        return fallback
    try:
        fps = parse_fps(raw)
    except (ValueError, ZeroDivisionError) as exc:
        raise HTTPException(status_code=422, detail=f"帧率看不懂：{raw!r}") from exc
    if fps <= 0:
        raise HTTPException(status_code=422, detail=f"帧率要大于 0，收到 {raw!r}")
    return fps


@router.post("/projects/{project_id}/subtitles/import",
             response_model=ImportSrtResponse,
             responses={404: {}, 409: {}, 422: {}}, tags=["subtitles"])
def import_subtitles(request: Request, project_id: str,
                     body: ImportSrtRequest) -> ImportSrtResponse:
    """用外部 SRT 整体替换时间轴字幕。只换 lines，样式和开关保留。"""
    state = request.app.state
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)

    try:
        cues = parse_srt(body.content)
        lines, warnings = cues_to_lines(cues, timeline.fps,
                                        timeline.duration_frames)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    subtitles = dict(timeline.subtitles or {})
    subtitles["lines"] = lines
    data = dict(record.timeline)
    data["subtitles"] = subtitles

    saved = apply_support.save_timeline(state, project_id, data, body.version)
    return ImportSrtResponse(version=saved.version, lines=lines, warnings=warnings)


@router.get("/projects/{project_id}/subtitles/export.srt", tags=["subtitles"])
def export_subtitles(request: Request, project_id: str,
                     scope: str = Query(default="all")) -> Response:
    """把时间轴字幕导出成标准 SRT 附件，文件名用工程标题。

    `scope=all`（默认）：整轨字幕，交付/校对用，老调用行为不变。
    `scope=visible`：和出片/预览同一套可见性规则（`subtitle_visibility`），
    只导普通工程真正会烧进画面的行；数字人/无 broll 工程仍是整轨。
    """
    if scope not in ("all", "visible"):
        raise HTTPException(
            status_code=422,
            detail=f"scope 只能是 all 或 visible，收到「{scope}」")
    state = request.app.state
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    if scope == "visible":
        lines = visible_raw_lines(timeline)
    else:
        lines = list((timeline.subtitles or {}).get("lines") or [])
    content = lines_to_srt(lines, timeline.fps)

    filename = f"{_export_name(record.title)}.srt"
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


def _export_name(title: str) -> str:
    """导出文件名只留安全字符（标题里可能有斜杠/引号）；空标题给默认名。"""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(title or "")).strip(" .")
    return cleaned or "subtitles"


@router.post("/projects/{project_id}/subtitles/rebuild",
             response_model=RebuildSubtitlesResponse,
             responses={404: {}, 409: {}, 422: {}}, tags=["subtitles"])
def rebuild_subtitles(request: Request, project_id: str,
                      body: RebuildSubtitlesRequest) -> RebuildSubtitlesResponse:
    """按源片文案重建当前空镜区间内的全部字幕（去重、完整、逐行样式）。"""
    state = request.app.state
    try:
        result = apply_flow.rebuild_subtitles_to_timeline(state, project_id, body.version)
    except apply_subtitles.SubtitleWorkError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return RebuildSubtitlesResponse(version=result["version"],
                                    lines=result["lines"],
                                    warnings=result["warnings"])


@router.post("/projects/{project_id}/subtitles/detect",
             response_model=DetectSubtitlesResponse,
             responses={404: {}, 422: {}}, tags=["subtitles"])
def detect_subtitles_range(request: Request, project_id: str,
                           body: DetectSubtitlesRequest) -> DetectSubtitlesResponse:
    """按成片帧区间取原片字幕（只读：不写时间轴、不上锁、不量样式）。"""
    try:
        result = detect_subtitles(request.app.state, project_id,
                                  body.start_frame, body.end_frame)
    except SubtitleDetectError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DetectSubtitlesResponse(**result)


@router.post("/projects/{project_id}/subtitles/style/measure",
             response_model=MeasureStyleResponse,
             responses={404: {}, 409: {}, 422: {}}, tags=["subtitles"])
def measure_subtitle_style(request: Request, project_id: str,
                           body: MeasureStyleRequest) -> MeasureStyleResponse:
    """只重新量样式 + 逐行覆盖，一个字都不改。"""
    state = request.app.state
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    try:
        subtitles, warnings = apply_subtitles.measure_timeline_style(state, timeline)
    except apply_subtitles.SubtitleWorkError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    saved = _save_subtitles(state, record, subtitles, body.version)
    line_styles = {str(line.get("id")): line["style_override"]
                   for line in subtitles.get("lines") or []
                   if line.get("style_override")}
    return MeasureStyleResponse(version=saved.version,
                                style=subtitles.get("style"),
                                line_styles=line_styles, warnings=warnings)


def _save_subtitles(state, record, subtitles: dict, version: int):
    """把新的 subtitles 字段整份写回时间轴（乐观锁在 apply_support 里）。"""
    data = dict(record.timeline)
    data["subtitles"] = subtitles
    return apply_support.save_timeline(state, record.id, data, version)

