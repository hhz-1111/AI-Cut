"""预览里的整行特效：把每行烘焙结果换成前端能吃的帧地址。

单独一个文件是为了守住 `preview_subtitles.py` 的 300 行红线。
预览和出片有一点必须一致：**烘不出来的行不能从 ASS 里摘掉**。所以这里除了
返回帧地址，还要返回"哪些行没烘成"，让调用方退回 ASS（否则预览里整行字消失）。

预览按**工程帧率**烘焙动画/特效帧（用户 2026-11-14 指令，不再固定 30）：
`anim.fps` = 工程 fps，帧号和出片一一对应。画布按 540/720/1080 三档由
`_preview_canvas` 决定；导出仍按导出帧率，不受影响。
"""

from fractions import Fraction

from ..domain.render.rules import PlanWarning
from ..domain.render.subtitle_overlays import row_effect_specs_of
from ..infra.render import effect_gl_material
from ..infra.media.preview_quality import DEFAULT_QUALITY, QUALITIES
from . import preview_effect_cache

#: 预览不再缩画布/抽帧，直接复用出片画布和全部帧（预览=成片）。
#: 第一次烘会慢几秒，但避免预览和成片两个观感。


def effects_of(state, lines, style, canvas, fps, warnings: list,
               playhead_sec: float | None = None, gl: bool = False,
               quality: int = DEFAULT_QUALITY) -> dict:
    """返回 {'effects', 'skip', 'pending', 'gl_pending'}。

    预览不现烘（一行 1080p 要十几秒，前端早 abort 了）：只查缓存，没烘过的行踢后台任务、
    这一轮先留在 ASS（有字），前端收到 `pending` 后再拉一次。
    `gl=True` 时 snow 行再挂 GL 材质地址；材料没就绪只置 `gl_pending`，这一轮照旧画 2D 帧。
    """
    baker = effect_baker(state)
    if baker is None:
        return {"effects": [], "skip": set(), "pending": False, "gl_pending": False}
    rate = Fraction(fps)
    #: 灰度开关：默认关。任何缓存异常都降级为"这次不缓存"，不影响预览接口。
    cache = preview_effect_cache.cache_for(state)
    effects = []
    skip = set()
    pending = False
    gl_pending = False
    small = _preview_canvas(canvas, quality)
    raw = _near_first(row_effect_specs_of(lines, style, small), playhead_sec, rate)
    for spec in _samples(raw):
        cache_key = _cache_key(cache, baker, spec, small, quality, gl, rate)
        if cache is not None and cache_key is not None:
            hit = cache.get(cache_key)
            if hit is not None:
                effects.append(hit)
                continue
        try:
            status = baker.preview.status(spec, rate)
            baked = (baker.preview.cached(spec, rate)
                     if status == "done" else None)
        except Exception:  # noqa: BLE001 —— 参数表/队列异常只影响这一行
            _warn(warnings, f"「{spec.text}」的整行特效没烘出来，预览里这一行按普通字幕")
            skip.add((spec.start_frame, spec.text))
            continue
        if baked is not None:
            gl_item, gl_waiting = _gl_of(baker, spec, rate) if gl else (None, False)
            gl_pending = gl_pending or gl_waiting
            item = _item_of(spec, baked, canvas, rate, gl_item)
            _remember(cache, cache_key, spec, baked, item, gl_item, gl_waiting, baker, gl)
            effects.append(item)
            continue
        skip.add((spec.start_frame, spec.text))
        if status in ("new", "running"):
            baker.preview.request(spec, rate)
            pending = True
        elif status == "failed":
            _warn(warnings, f"「{spec.text}」的整行特效没烘出来，预览里这一行按普通字幕")
    return {"effects": effects, "skip": skip, "pending": pending,
            "gl_pending": gl_pending}


def _cache_key(cache, baker, spec, small, quality, gl, project_fps):
    """缓存键；缓存关着/算不出来都返回 None（异常吞掉，绝不影响预览）。"""
    if cache is None:
        return None
    try:
        return cache.key_for(baker, spec, small, quality, gl, project_fps,
                             project_fps=project_fps)
    except Exception:  # noqa: BLE001
        return None


def _remember(cache, key, spec, baked, item, gl_item, gl_waiting, baker, gl) -> None:
    """只缓存"就绪"结果：烘焙没好的、GL 材质还没好的都不缓存（否则会返回陈旧 pending）。"""
    if cache is None or key is None:
        return
    if gl and spec.effect_id == "snow" and (gl_item is None or gl_waiting):
        return
    paths = [baked.still_path, baked.frame_path(baked.frame_count - 1)]
    if gl_item is not None:
        paths.append(baker.cache_dir / gl_item["key"] / "gl" / "manifest.json")
    try:
        cache.put(key, item, paths)
    except Exception:  # noqa: BLE001
        return


def _gl_of(baker, spec, rate) -> tuple[dict | None, bool]:
    """snow 行的 GL 材质：就绪返回 gl 块，还在算返回 pending，失败/不支持都返回没有。"""
    return effect_gl_material.attach(baker, spec, rate)


def _samples(specs: list) -> list:
    """只要真的有动画帧的行（原地用 spec 的帧号，工程 fps 就是烘焙帧率）。"""
    return [spec for spec in specs if spec.anim_frames > 0]


def _near_first(specs: list, playhead_sec: float | None, fps) -> list:
    """播放头附近的行排前面：后台一次只烘一行，先烘用户正在看的那行。"""
    if playhead_sec is None:
        return specs
    return sorted(specs, key=lambda spec: abs(
        spec.start_frame / float(fps) - playhead_sec))


def _item_of(spec, baked, canvas, project_fps,
             gl_item: dict | None = None) -> dict:
    """时间用原 spec + 工程 fps；anim.fps=工程 fps（和出片帧号一一对应）。"""
    base = f"/api/subtitles/effect/frames/{baked.key}"
    start_sec = spec.start_frame / float(project_fps)
    anim_end = min(spec.start_frame + spec.anim_frames, spec.end_frame)
    return {
        "effect": spec.effect_id,
        "text": spec.text,
        "start_sec": start_sec,
        "end_sec": spec.end_frame / float(project_fps),
        "w": canvas[0],
        "h": canvas[1],
        "image_url": f"{base}/still.png",
        # GL 材质材料（只有 snow 行、只有 `gl=1` 且材料就绪时才有；前端拿它走 WebGL）
        "gl": gl_item,
        "anim": {
            "start_sec": start_sec,
            "end_sec": anim_end / float(project_fps),
            "fps": float(project_fps),
            "frame_count": baked.frame_count,
            "frame_url": f"{base}/{{index}}.png",
            "still_url": f"{base}/still.png",
            # 帧图是缩过的，但都按工程画布坐标铺满（前端 drawImage 会拉伸回来）
            "x": 0, "y": 0, "w": canvas[0], "h": canvas[1],
            "frame_x": 0, "frame_y": 0,
            "frame_w": canvas[0], "frame_h": canvas[1],
        },
    }


#: 预览画质三档（用户 2026-11-13 点名）：540 流畅 / 720 清晰 / 1080 原画质。
PREVIEW_QUALITIES = QUALITIES


def _preview_canvas(canvas: tuple[int, int], quality: int = DEFAULT_QUALITY) -> tuple[int, int]:
    """按画质档位算烘焙画布：1080 就是工程画布原尺寸（和出片同源）。

    540/720 只缩不放大（工程本身更小就保持工程尺寸），宽按比例取整后偶数化；
    非法档位直接报错，由接口层翻成 422。
    """
    if quality not in PREVIEW_QUALITIES:
        raise ValueError(f"预览画质只支持 540/720/1080，收到：{quality}")
    width, height = canvas
    if quality == 1080:
        return (width, height)
    target = min(quality, height)
    if height <= target:
        return (width, height)
    scaled = max(2, round(width * target / float(height)))
    if scaled % 2:
        scaled += 1
    return (scaled, target)


def _warn(warnings: list, message: str) -> None:
    if any(getattr(item, "message", item) == message for item in warnings):
        return
    warnings.append(PlanWarning("EFFECT_PREVIEW", message))


def effect_baker(state):
    """整行特效烘焙器；不可用时返回 None（那些行留在 ASS 里）。"""
    builder = getattr(state, "effect_baker", None)
    if builder is None:
        return None
    try:
        return builder if builder.available() else None
    except Exception:  # noqa: BLE001 —— 探测失败等于不可用
        return None
