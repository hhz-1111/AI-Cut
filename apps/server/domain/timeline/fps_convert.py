"""工程帧率 ↔ 源片帧率换算（纯函数，帧号仍然一律 int）。

为什么单独一个文件：工程 fps 和源片 fps 解耦以后，数据分成两套时间基准 ——
检测/OCR/配镜计划是**源帧**（它们直接读源视频），时间轴/字幕/渲染是**工程帧**。
两套基准只在几个固定边界上换算；散在四五个模块里迟早写歪（一处 round、一处截断，
差一帧就是字幕/空镜错位）。所以入口只留在这里。

旧工程没有 `base.source_fps`（或等于工程 fps）时，所有换算都是恒等：
`plan_at_fps` / `script_at_fps` 直接返回原对象，保证旧工程逐字节不变。
"""

from fractions import Fraction

from .timecode import DEFAULT_FPS, parse_fps


def source_fps_of(timeline) -> Fraction:
    """工程的源片帧率；旧工程没记 `source_fps` 就按工程帧率（= 旧行为）。"""
    raw = (timeline.base or {}).get("source_fps")
    if raw in (None, ""):
        return timeline.fps
    try:
        return parse_fps(raw)
    except (ValueError, ZeroDivisionError):
        return timeline.fps


def project_fps_of(timeline) -> Fraction:
    """工程帧率；极端情况下时间轴缺 / 写坏就给默认 30。"""
    try:
        return timeline.fps if timeline.fps and timeline.fps > 0 else DEFAULT_FPS
    except (AttributeError, TypeError):
        return DEFAULT_FPS


def scale_frame(frame: int, from_fps, to_fps) -> int:
    """一帧从一种帧率换到另一种：四舍五入（截断会系统性偏小、尾部少一帧）。"""
    if _same(from_fps, to_fps):
        return int(frame)
    return int(round(Fraction(int(frame)) * Fraction(to_fps) / Fraction(from_fps)))


def scale_ranges(ranges, from_fps, to_fps) -> list[tuple[int, int]]:
    """半开区间列表整体换基准。"""
    return [(scale_frame(start, from_fps, to_fps),
             scale_frame(end, from_fps, to_fps)) for start, end in ranges]


def plan_at_fps(plan: dict, from_fps, to_fps) -> dict:
    """把配镜计划从源帧换成工程帧（采纳时用）。

    只动"位置"帧号；`pieces[].src_in_frame` 是**素材内部偏移**，跟时间轴无关，不转。
    """
    if plan is None or _same(from_fps, to_fps):
        return plan
    data = dict(plan)
    data["fps"] = float(to_fps)
    data["total_frames"] = scale_frame(plan.get("total_frames", 0), from_fps, to_fps)
    data["segments"] = [_segment_at_fps(segment, from_fps, to_fps)
                        for segment in plan.get("segments") or []]
    data["source_intervals"] = [
        {**item,
         "start_frame": scale_frame(item.get("start_frame", 0), from_fps, to_fps),
         "end_frame": scale_frame(item.get("end_frame", 0), from_fps, to_fps)}
        for item in plan.get("source_intervals") or []]
    return data


def script_at_fps(script, from_fps, to_fps):
    """把源片文案（源帧）换成工程帧；帧率相同原样返回（调用方按对象比较也行）。"""
    if script is None or _same(from_fps, to_fps):
        return script
    from ..video.script import Caption, VideoScript

    captions = tuple(
        Caption(start_frame=scale_frame(item.start_frame, from_fps, to_fps),
                end_frame=scale_frame(item.end_frame, from_fps, to_fps),
                text=item.text)
        for item in script.captions)
    return VideoScript(asset_id=script.asset_id, captions=captions)


def _segment_at_fps(segment: dict, from_fps, to_fps) -> dict:
    item = dict(segment)
    item["start_frame"] = scale_frame(segment.get("start_frame", 0), from_fps, to_fps)
    item["end_frame"] = scale_frame(segment.get("end_frame", 0), from_fps, to_fps)
    for field in ("block_start_frame", "block_end_frame"):
        if field in segment:
            item[field] = scale_frame(segment.get(field, 0), from_fps, to_fps)
    item["pieces"] = [_piece_at_fps(piece, from_fps, to_fps)
                      for piece in segment.get("pieces") or []]
    return item


def _piece_at_fps(piece: dict, from_fps, to_fps) -> dict:
    item = dict(piece)
    item["start_frame"] = scale_frame(piece.get("start_frame", 0), from_fps, to_fps)
    item["end_frame"] = scale_frame(piece.get("end_frame", 0), from_fps, to_fps)
    return item


def _same(left, right) -> bool:
    return Fraction(left) == Fraction(right)
