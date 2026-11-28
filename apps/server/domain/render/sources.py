"""给工程指定源片。

这是"新建工程之后第一步要干的事"：告诉它拿哪条片子当口播原片。
业务规则在这里，不在接口里 —— 接口只负责转发。

为什么要有个动作，而不是让前端自己拼时间轴：
源片的宽高、帧数、帧率都得**探测**才知道。让前端拼，等于把探测结果
抄来抄去，抄错一个数就是画面比例不对。

**2026-11-14 起新工程帧率 = 源片帧率**：第一次给空工程指定源片时，
`timeline.fps` 直接取探测到的源片 fps；已有内容或再次换源片都不改
（否则已经排好的字幕/空镜/clips 帧号会换一种秒数解释，全错位）。
`CUT_PROJECT_FPS_FROM_SOURCE=0` 可退回 2026-11-13 的"固定 30"。

工程 fps 和源片 fps 解耦的换算仍保留：渲染时把工程帧换回源帧去 trim
（见 graph.py），素材/旧工程都靠它，不能因为新工程 fps 相等就删。
"""

import os
from fractions import Fraction

from ..timeline.timecode import DEFAULT_FPS, parse_fps
from .assets import AssetResolver, MediaProbe
from .rules import TimelineToPlanError

DEFAULT_LOUDNESS = {"enabled": True, "i": -14.0, "tp": -1.5}

#: 新工程帧率跟随源片的开关。默认开；设成 0/false/off/no 就退回"固定 30"。
FLAG_ENV = "CUT_PROJECT_FPS_FROM_SOURCE"

#: 显式关：不设 = 默认开；设成这些值才关。
_FALSY = {"0", "false", "off", "no"}


def apply_source(timeline, asset_id: str, resolver: AssetResolver,
                 probe: MediaProbe, start_frame: int = 0) -> object:
    """把源片填进时间轴，返回新的时间轴。

    一起定下来的是：画布尺寸（定案：默认用源片尺寸）、成片长度、工程帧率
    （仅空工程第一次上传时跟源片）、源片帧率。`start_frame` 的单位是工程帧。
    """
    details = _probe_source(resolver, probe, asset_id)
    source_fps = _source_fps(details)
    if _takes_source_fps(timeline):
        timeline.fps = source_fps
    project_fps = _project_fps(timeline)
    total = _project_frames(details, source_fps, project_fps)
    _check_start(start_frame, total)

    timeline.base = {
        "asset_id": asset_id,
        "in_frame": int(start_frame),
        "out_frame": int(total),
        "source_fps": str(source_fps),
        "audio": {"loudnorm": dict(DEFAULT_LOUDNESS)},
    }
    timeline.duration_frames = total - int(start_frame)
    timeline.fps = project_fps
    timeline.canvas = {
        "w": details.width,
        "h": details.height,
        "bg": (timeline.canvas or {}).get("bg") or "#000000",
    }
    _clamp_brolls(timeline)
    return timeline


def _takes_source_fps(timeline) -> bool:
    """这次要不要把工程帧率改成源片帧率：只有"空工程第一次指定源片"才改。

    已有内容（空镜/字幕/音轨/clips/时长）或已经指定过源片，都不动 fps ——
    帧号是工程帧口径，改 fps 等于把它们的秒数全换掉。
    """
    if not flag_enabled():
        return False
    return not _has_content(timeline)


def flag_enabled(env=None) -> bool:
    """开关。默认开：不设 = 开；设成 0/false/off/no 才关。"""
    raw = (env or os.environ).get(FLAG_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in _FALSY


def _has_content(timeline) -> bool:
    base = timeline.base or {}
    subtitles = timeline.subtitles or {}
    return bool(base.get("asset_id") or base.get("clips")
                or timeline.brolls or timeline.audio_tracks
                or timeline.image_overlays or subtitles.get("lines")
                or int(timeline.duration_frames or 0) > 0)


def _probe_source(resolver: AssetResolver, probe: MediaProbe, asset_id: str):
    label = resolver.name_of(asset_id)
    try:
        path = resolver.path_of(asset_id)
    except Exception as exc:  # noqa: BLE001 —— 素材库的报错已经是人话了
        raise TimelineToPlanError(str(exc)) from exc

    details = probe.details_of(path)
    if not details.has_video:
        raise TimelineToPlanError(f"素材 {label} 没有画面，不能当源片")
    return details


def _project_fps(timeline) -> Fraction:
    """工程帧率：时间轴有就用，没有/写坏就用默认 30。"""
    try:
        fps = timeline.fps
        if fps and fps > 0:
            return fps
    except (AttributeError, TypeError):
        pass
    return DEFAULT_FPS


def _source_fps(details) -> Fraction:
    """探测到的源片帧率；探测不出（0）就按默认 30 算。"""
    try:
        fps = parse_fps(details.fps)
    except (ValueError, ZeroDivisionError):
        return DEFAULT_FPS
    return fps if fps > 0 else DEFAULT_FPS


def _project_frames(details, source_fps: Fraction, project_fps: Fraction) -> int:
    """源片总长换算成工程帧。

    用 `帧数/源fps` 精确算秒，**不用探测的 duration_sec**：后者是四舍五入过的，
    29.97fps 的长片会把整秒误差攒到几帧。round 保证 1445@25 → 1734@30 这类
    对齐；工程 fps == 源 fps 时结果正好是源帧数。
    """
    seconds = Fraction(max(int(details.frame_count), 1), 1) / source_fps
    return max(1, int(round(seconds * project_fps)))


def _check_start(start_frame: int, total_frames: int) -> None:
    if start_frame < 0 or start_frame >= total_frames:
        raise TimelineToPlanError(
            f"起点第 {start_frame} 帧超出了片子长度（工程共 {total_frames} 帧）"
        )


def _clamp_brolls(timeline) -> None:
    """换了源片之后，原来越界的空镜要收回来，不能留着。"""
    for broll in timeline.brolls:
        broll.start_frame = min(broll.start_frame, max(timeline.duration_frames - 1, 0))
        broll.end_frame = min(broll.end_frame, timeline.duration_frames)
        if broll.end_frame <= broll.start_frame:
            broll.end_frame = min(broll.start_frame + 1, timeline.duration_frames)
