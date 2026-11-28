"""字幕可见性：哪些字幕行会真的进画面（出片 / 预览 / 导出预检共用一条规则）。

普通换空镜工程：空镜区间外的画面还是原片，原片字幕本来就在，再烧一遍会重影，
所以只烧「与 brolls 并集有交」的行 —— 相交就整行保留，不裁半句。
数字人成片工程（`meta.digital_task_id`）和没有空镜的纯字幕工程：字幕是整轨文案，
全部保留。

纯函数、不碰文件：出片（`subtitle_track`）和预览（`preview_subtitles`）必须走这
同一套，否则会出现「预览看得到、成片没有」这种最伤人的不一致。
"""

from __future__ import annotations


def broll_ranges_of(brolls) -> list[tuple[int, int]]:
    """brolls（Timeline 的 Broll 对象或原始 dict）→ 半开帧区间列表。"""
    rows = []
    for broll in brolls or ():
        if isinstance(broll, dict):
            start = int(broll.get("start_frame", 0) or 0)
            end = int(broll.get("end_frame", 0) or 0)
        else:
            start = int(getattr(broll, "start_frame", 0) or 0)
            end = int(getattr(broll, "end_frame", 0) or 0)
        if end > start:
            rows.append((start, end))
    return sorted(rows)


def filter_lines(raw_lines, broll_ranges, digital: bool = False) -> list[dict]:
    """按可见性过滤原始字幕行（dict）。digital 或没有空镜区间 = 整轨保留。"""
    ranges = list(broll_ranges or ())
    if digital or not ranges:
        return list(raw_lines or ())
    return [line for line in raw_lines or () if _visible(line, ranges)]


def visible_subtitles(subtitles: dict, broll_ranges, digital: bool = False) -> dict:
    """草稿 subtitles → 过滤后的副本（预览用，不改原来的 dict）。"""
    filtered = dict(subtitles or {})
    filtered["lines"] = filter_lines(
        filtered.get("lines") or (), _ranges_of_payload(broll_ranges), digital)
    return filtered


def visible_raw_lines(timeline) -> list[dict]:
    """时间轴里真正会进画面的字幕行（出片/预检共用的入口）。"""
    subtitles = getattr(timeline, "subtitles", None) or {}
    ranges = broll_ranges_of(getattr(timeline, "brolls", ()) or ())
    digital = bool(getattr(timeline, "is_digital_human", False))
    return filter_lines(subtitles.get("lines") or (), ranges, digital)


def _visible(line, ranges) -> bool:
    start = int(line.get("start_frame", 0) or 0)
    end = int(line.get("end_frame", 0) or 0)
    return any(start < range_end and end > range_start
               for range_start, range_end in ranges)


def _ranges_of_payload(broll_ranges) -> list[tuple[int, int]]:
    """预览 payload 里的 [[start, end], ...] → 半开区间；坏项跳过。"""
    rows = []
    for item in broll_ranges or ():
        try:
            start, end = int(item[0]), int(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if end > start:
            rows.append((start, end))
    return rows
