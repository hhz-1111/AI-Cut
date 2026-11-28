"""按"编辑器里的草稿字幕"生成 ASS 文本（只算不存）。

为什么要有这个接口：前端要拿**和出片同一个 libass** 来预览（JASSUB），
但用户可能还没保存。所以这里收草稿 payload、套用和出片完全一样的样式解析 /
动画解析 / 花字解析 / ASS 生成，返回文本；不写文件、不碰时间轴。

复用 `subtitle_track` / `subtitle_huazi` 里那几套解析，保证预览和出片走同一条
代码路 —— 两边各写一套才是最容易对不上的。

花字行**不进 ASS**（否则会和花字图重影），这里顺带把它们的 PNG 栅格出来并给出地址。
栅格器不可用时花字行照常留在 ASS 里，退回普通文字 + 一条提醒。
"""

from dataclasses import dataclass, replace
from fractions import Fraction

from fastapi import HTTPException, status

from ..domain.render.effect_layout import has_row_effect
from ..domain.render.subtitle_animation import animation_of
from ..domain.render.subtitle_huazi import huazi_of
from ..domain.render.subtitle_overlays import huazi_specs
from ..domain.subtitle import fit_width
from .preview_effects import effect_baker, effects_of
from ..domain.render.subtitle_track import subtitle_lines_of, subtitle_style
from ..domain.render.subtitle_visibility import visible_subtitles
from ..domain.render.texture_layout import texture_placements
from ..domain.subtitle import build
from ..domain.timeline.timecode import parse_fps
from ..infra.render import huazi_gl_material
from ..infra.render import huazi_anim_preview_queue, huazi_preview_queue
from .schemas_preview import PreviewCanvas, PreviewSubtitlesRequest

UNPROCESSABLE = status.HTTP_422_UNPROCESSABLE_CONTENT


@dataclass(frozen=True)
class _DraftTimeline:
    """只带字幕/画布/帧率的时间轴。

    `subtitle_lines_of` / `subtitle_style` 只读这三个字段，所以不用造整份 Timeline
    （造了反而要填一堆跟预览无关的必填项）。
    """

    subtitles: dict
    canvas: dict
    fps: Fraction


def preview_ass(state, body: PreviewSubtitlesRequest, gl: bool = False,
                quality: int = 540) -> dict:
    """草稿 → ASS 文本 + 提醒 + 贴图 + 花字 + 整行特效；`gl=1` 时附带 GL 材质地址。"""
    fps = _fps_of(body.fps)
    canvas = _canvas_of(body.canvas)
    subtitles = visible_subtitles(body.subtitles or {}, body.broll_ranges,
                                  body.digital_track)
    timeline = _DraftTimeline(subtitles=subtitles, fps=fps,
                              canvas={"w": canvas[0], "h": canvas[1]})
    warnings: list = []
    style, context, factory, baker, catalog = _context_of(state, timeline, canvas, fps, warnings)
    lines = _lines_of(context, warnings, effects_usable=baker is not None)
    result = effects_of(state, lines, style, canvas, fps, warnings,
                        playhead_sec=body.playhead_sec, gl=gl, quality=quality)
    if result["skip"]:
        # 没烘好/烘失败的行退回 ASS（否则整行字消失）。退回时去掉动画：旧近似动画
        # 是逐字事件 + \blur14，JASSUB 每帧要重画好几层；先静态显示，烘好下一轮自动换帧层。
        lines = _lines_of(context, warnings, effects_usable=True,
                          effect_skip=frozenset(result["skip"]))
        lines = _static_lines(lines, result["skip"])
    huazi_items, huazi_pending, huazi_gl_pending, huazi_retry = (
        _huazi_of(state, lines, style, canvas, fps, warnings, gl=gl)
        if factory else ([], set(), False, False))
    # 花字图还没栅格好的行先留在 ASS：否则这一轮文字会消失（只有透明底，看不到字）。
    plain = [line for line in lines
             if (line.huazi is None or line.line_id in huazi_pending)
             and not has_row_effect(line)]
    document = build(plain, style, canvas, fps, catalog=catalog)
    # 整行特效可用时不再返回旧的 DOM 粒子贴图：金粉/冰雪行由帧层负责，
    # 旧贴图层是几百个 DOM 粒子 + 模糊，一选中动画预览就卡（而且会和帧层重影）。
    textures = [] if baker is not None else _textures_of(
        state, lines, style, canvas, catalog, fps)
    return {
        "ass": document.content,
        "warnings": _messages(warnings),
        "textures": textures,
        "huazi": huazi_items,
        "huazi_pending": bool(huazi_pending) or huazi_retry,
        "effects": result["effects"],
        "effects_pending": result["pending"],
        "gl_pending": result["gl_pending"] or huazi_gl_pending,
    }


def _context_of(state, timeline, canvas, fps, warnings: list):
    """样式/目录/花字栅格器这些一次备好，别在预览主流程里散着写。"""
    style = subtitle_style(timeline, canvas, getattr(state, "style_template", None),
                           warnings)
    factory = _usable_factory(state)
    # 栅格器不可用时不要把花字表交给行解析：否则选字花字会把 ASS 文字设透明，
    # 但没有 PNG 顶上来，预览里那几个字就消失了（出片那边也是同样的兜底）。
    huazi_catalog = getattr(state, "huazi_catalog", None) if factory else None
    context = (timeline, style, canvas, getattr(state, "animation_catalog", None),
               huazi_catalog, factory, fps)
    return style, context, factory, effect_baker(state), context[3]


def _static_lines(lines, keys: set):
    """这些行先按静态文字显示（去掉入场动画），等整行特效烘好再换帧层。"""
    if not keys:
        return lines
    return [replace(line, animation=None)
            if (line.start_frame, line.text) in keys else line
            for line in lines]


def _lines_of(context, warnings: list, effects_usable: bool,
              effect_skip=None):
    """按出片规则算字幕行（预览和退回时各算一次，必须走同一个函数）。

    缩字也走同一套（`fit_width`）：预览里看着放得下、出片却缩了字号是最伤人的
    不一致。这里再套一次是幂等的 —— 已经缩到限宽的行比例为 1。

    逐行 `style_override` 这里**不做任何预览侧过滤**：要不要生效只由
    `subtitle_track.subtitle_lines_of` 按 `style_source.kind` 判断（预览和出片
    共用同一条规则，2.6 起前端也不再提前删 override）。

    只有逐行换字体例外：JASSUB 预览只有主字体文件，换字体的行会因找不到字形
    整行不画（实测 e268「身材凹凸有致」在预览里整行消失）。预览统一回主字体，
    其它覆盖字段照旧；出片仍用用户/量测的字体。
    """
    timeline, style, canvas, catalog, huazi_catalog, factory, fps = context
    timeline = _preview_font_fallback(timeline)
    resolver = animation_of(timeline.subtitles, catalog, fps, warnings,
                            effects_usable=effects_usable,
                            effect_skip=effect_skip)
    resolve_huazi = huazi_of(huazi_catalog if factory else None, warnings)
    lines = subtitle_lines_of(timeline, style, canvas, warnings,
                              animation_resolver=resolver,
                              huazi_resolver=resolve_huazi)
    if not fit_width.applies(timeline.subtitles):
        return lines
    return fit_width.fit(lines, style, canvas)


def _preview_font_fallback(timeline):
    """逐行字体覆盖在预览里退回主字体，避免整行画不出来。"""
    subtitles = dict(timeline.subtitles or {})
    main = str((subtitles.get("style") or {}).get("font") or "")
    rows = []
    for raw in subtitles.get("lines") or []:
        line = dict(raw)
        override = line.get("style_override")
        if isinstance(override, dict) and override.get("font") and str(override["font"]) != main:
            kept = {key: value for key, value in override.items()
                    if key not in ("font", "_manual", "_manual_fields")}
            # 只换了字体的 override 在预览里退回主字体；带了字号/颜色/位置等字段的
            # override 仍保证预览和出片一致（JASSUB 有主字体就能画出来）。
            if not kept:
                line.pop("style_override", None)
            else:
                line["style_override"] = dict(override)
        rows.append(line)
    if rows:
        subtitles["lines"] = rows
    try:
        return replace(timeline, subtitles=subtitles)
    except TypeError:
        # 单测里的轻量 timeline 不是 dataclass；预览只读这几个字段，直接改也行
        timeline.subtitles = subtitles
        return timeline


def _messages(warnings: list) -> list[str]:
    """同一行可能被算两次（退回重排），提醒按内容去重后再给前端。"""
    seen = []
    for item in warnings:
        message = getattr(item, "message", str(item))
        if message not in seen:
            seen.append(message)
    return seen


def _usable_factory(state):
    """花字栅格器能用才返回它；否则花字行留在 ASS 里（预览至少还有字）。"""
    factory = getattr(state, "huazi_factory", None)
    if factory is None:
        return None
    try:
        return factory if factory.available() else None
    except Exception:  # noqa: BLE001 —— 探测失败等于不可用
        return None


def _huazi_of(state, lines, style, canvas, fps, warnings: list,
              gl: bool = False) -> tuple[list[dict], set[str], bool, bool]:
    """花字行的图片地址 + 时段；缺图的排后台栅格。

    静态花字是整画布一张图；动画花字按**工程 fps** 烘焙预览帧（和出片同一套帧号），
    `gl=True` 时再给动画行挂 WebGL 材料（没就绪只置 gl_pending，前端照画 2D 帧）。
    动画帧还没烘好时先用静态整行花字顶着，所以只有"这一轮真的没图可画"的行才留在 ASS。
    返回（已就绪条目, 还在后台栅格的行 id 集合, GL 材料是否还在后台生成,
    还要不要继续轮询）。
    """
    factory = state.huazi_factory
    baker = _baker_of(state, fps)
    animation_catalog = getattr(state, "animation_catalog", None)
    huazi: list[dict] = []
    pending: set[str] = set()
    gl_pending = False
    retry = False
    warned: set[str] = set()
    advance_of = getattr(getattr(state, "fonts", None), "advance_of", None)
    for spec in huazi_specs(lines, style, canvas, factory.catalog, advance_of):
        _warn_missing_textures(factory, spec, warnings, warned)
        preset = _preset_of(baker, spec, animation_catalog)
        if preset is not None:
            item, waiting, gl_waiting, anim_retry = _anim_huazi_of(
                state, factory, baker, spec, preset, fps, gl)
            gl_pending = gl_pending or gl_waiting
            if anim_retry and huazi_anim_preview_queue.failed(baker, spec, preset):
                # 烘失败是终态（队列不会自动重试）：静态图已经顶着，这回别再空轮询。
                anim_retry = False
                _warn_animation_failed(spec, warnings, warned)
            retry = retry or anim_retry
        else:
            item, waiting = _static_huazi_of(factory, spec, canvas, fps)
        if waiting and item is None:
            # 空 line_id 也加：plain 的条件会把这一行留在 ASS，不会把文字弄丢。
            pending.add(spec.line_id or "")
        if item is not None:
            huazi.append(item)
    return huazi, pending, gl_pending, retry


def _anim_huazi_of(state, factory, baker, spec, preset, project_fps, gl: bool):
    """带动画的一行：按工程帧率烘焙，时间也用工程 fps 换算。

    动画帧还没烘好时先用**静态整行花字 PNG** 顶着（和出片 `service._baked_of` 的
    兜底一致）：预览不能退回 ASS 白字，否则看起来就是"花字被动画顶掉了"。
    第 4 个返回值是"还要不要继续轮询"——静态图已经在显示时，这一行不能再留在
    ASS 里，否则会和花字图叠成双份。
    """
    baked = huazi_anim_preview_queue.cached(baker, spec, preset)
    if baked is None:
        huazi_anim_preview_queue.request(baker, spec, preset)
        fallback, waiting = _static_huazi_of(factory, spec,
                                             (spec.canvas_w, spec.canvas_h),
                                             project_fps)
        return fallback, waiting, False, True
    # 动画帧已经烘好；整行 PNG 有缓存才用它当定格图，没有再退回烘焙的 still。
    line_path = (factory(spec)
                 if huazi_preview_queue.is_cached(factory, spec) else None)
    line_key = factory.key_of(spec) if line_path else ""
    gl_item, gl_pending = (None, False)
    if gl:
        gl_item, gl_pending = huazi_gl_material.attach(state, factory, baker,
                                                      spec, preset, project_fps)
    return _anim_item(spec, baked, project_fps, line_key, gl_item), False, gl_pending, False


def _static_huazi_of(factory, spec, canvas, fps):
    """静态花字：没缓存就把栅格挪到后台线程，这一行先留在 ASS 里显示文字。"""
    if not huazi_preview_queue.is_cached(factory, spec):
        if spec.line_id:
            huazi_preview_queue.request(factory, spec)
            return None, True
    path = factory(spec)   # 没有 line_id 的行没法认回 ASS，只能同步栅格兜底
    if not path:
        return None, False
    return {
        "style": spec.style_id,
        "text": spec.text,
        "start_sec": spec.start_frame / float(fps),
        "end_sec": spec.end_frame / float(fps),
        "w": canvas[0],
        "h": canvas[1],
        "image_url": f"/api/subtitles/huazi/{factory.key_of(spec)}.png",
    }, False


def _warn_animation_failed(spec, warnings: list, warned: set[str]) -> None:
    """动画花字烘失败：静态图还在，给一句人话，别让用户以为花字丢了。"""
    message = (f"「{spec.text}」这一行的花字动画烘焙失败，先按静态花字显示，"
               f"可以换一个动画或稍后重试")
    if message in warned:
        return
    warned.add(message)
    warnings.append(message)


def _warn_missing_textures(factory, spec, warnings: list, warned: set[str]) -> None:
    """贴图素材缺了：不崩，但裂纹/光斑会没有——预览里也得说清楚。"""
    missing = factory.missing_textures(spec)
    if not missing:
        return
    message = (f"「{spec.text}」的花字缺贴图素材（{'、'.join(missing)}），"
               f"裂纹/光泽会显示不出来")
    if message in warned:
        return
    warned.add(message)
    warnings.append(message)


def _baker_of(state, fps):
    maker = getattr(state, "huazi_bake_factory", None)
    chars = getattr(state, "huazi_chars", None)
    if maker is None or chars is None or not chars.available():
        return None
    return maker(fps)


def _preset_of(baker, spec, animation_catalog):
    """有动画且预设认识才返回 preset；否则 None（当静态花字处理）。"""
    preset_id = getattr(spec, "animation_preset", "")
    if baker is None or not preset_id or spec.animation_frames <= 0:
        return None
    try:
        return animation_catalog.get(preset_id)
    except (AttributeError, ValueError):
        return None


def _anim_item(spec, baked, project_fps, line_key: str = "",
               gl_item: dict | None = None) -> dict:
    """动画花字行：时间用原 spec + 工程 fps，anim.fps 也是工程 fps（预览=出片）。"""
    start_sec = spec.start_frame / float(project_fps)
    anim_end = min(spec.start_frame + spec.animation_frames, spec.end_frame)
    base = f"/api/subtitles/huazi/frames/{baked.key}"
    still_url = (f"/api/subtitles/huazi/{line_key}.png" if line_key else
                 f"{base}/still.png")
    return {
        "style": spec.style_id,
        "text": spec.text,
        "start_sec": start_sec,
        "end_sec": spec.end_frame / float(project_fps),
        "w": spec.canvas_w,
        "h": spec.canvas_h,
        "image_url": still_url,
        "gl": gl_item,
        "anim": {
            "start_sec": start_sec,
            "end_sec": anim_end / float(project_fps),
            "fps": float(project_fps),
            "frame_count": baked.frame_count,
            "frame_url": f"{base}/{{index}}.png",
            "still_url": still_url,
            "x": 0,
            "y": 0,
            "w": spec.canvas_w,
            "h": spec.canvas_h,
            "frame_x": baked.left,
            "frame_y": baked.top,
            "frame_w": baked.width,
            "frame_h": baked.height,
        },
    }


def _textures_of(state, lines, style, canvas, catalog, fps) -> list[dict]:
    """金粉/冰雪的贴图位置 + 帧地址（前端在预览里按时间换帧）。"""
    root = getattr(state, "texture_root", None)
    if not root:
        return []
    textures = []
    for item in texture_placements(lines, style, canvas, catalog):
        if item.end_frame <= item.start_frame:
            continue
        if not (root / item.texture / (item.pattern % 0)).is_file():
            continue
        textures.append({
            "texture": item.texture,
            "frames": item.sequence_frames,
            "start_sec": item.start_frame / float(fps),
            "end_sec": item.end_frame / float(fps),
            "x": item.x, "y": item.y,
            "w": item.width, "h": item.height,
            "frame_url": f"/api/subtitles/texture/{item.texture}/{{index}}",
        })
    return textures


def _fps_of(raw) -> Fraction:
    try:
        fps = parse_fps(raw)
    except (ValueError, ZeroDivisionError) as exc:
        raise HTTPException(status_code=UNPROCESSABLE,
                            detail=f"帧率看不懂：{raw!r}") from exc
    if fps <= 0:
        raise HTTPException(status_code=UNPROCESSABLE,
                            detail=f"帧率要大于 0，收到 {raw!r}")
    return fps


def _canvas_of(raw: PreviewCanvas) -> tuple[int, int]:
    """画布下限给个 16：再小 libass 也画不出字，与其出一张空白不如报清楚。"""
    if raw.w < 16 or raw.h < 16:
        raise HTTPException(status_code=UNPROCESSABLE,
                            detail=f"画布太小（{raw.w}×{raw.h}），至少要 16×16")
    return (raw.w, raw.h)
