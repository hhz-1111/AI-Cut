"""把整条时间轴裁成一段，供分段渲染用。

为什么不直接给 ffmpeg 加 `-ss`：字幕/花字/特效的帧号都是相对整条时间轴算的，
不先重基就会全部错位。这里先把时间轴裁干净，后面的施工单/ASS/滤镜图都按
"段内第 0 帧"重新生成，和整片渲染走同一条代码路。

半开区间 [start_frame, end_frame)：和全项目一致。
"""

from copy import deepcopy

from .clips import clips_of, crop_clips
from .models import Timeline


class SegmentError(ValueError):
    """片段范围不合法；消息要能直接给剪辑师看。"""


def crop_timeline(timeline: Timeline, start_frame: int, end_frame: int) -> Timeline:
    """裁出 [start_frame, end_frame) 这一段，帧号重基到 0。

    · base：老工程把 in_frame/out_frame 往后挪 start；有剪辑片段表就裁 clips 并重基；
    · 空镜：和片段求交、重基；从空镜中间开始时，素材的 src_in_frame 也要往后挪；
    · 字幕：和片段求交、重基（跨边界的行保留，起点夹到 0）；
    · BGM：和片段求交、重基；从 BGM 中间开始时记下素材偏移，渲染时 atrim+adelay。
    """
    start = _as_int(start_frame, "片段起点")
    end = _as_int(end_frame, "片段终点")
    if start < 0 or end <= start or end > timeline.duration_frames:
        raise SegmentError(
            f"片段范围不对：{start}~{end}（工程一共 {timeline.duration_frames} 帧）")

    data = deepcopy(timeline.to_dict())
    length = end - start
    data["duration_frames"] = length

    base = data.get("base") or {}
    data["base"] = _crop_base(base, start, end, timeline.duration_frames)

    data["brolls"] = _crop_brolls(data.get("brolls") or [], start, end)
    data["subtitles"] = _crop_subtitles(data.get("subtitles") or {}, start, end)
    data["audio_tracks"] = _crop_audio(data.get("audio_tracks") or [], start, end)
    return Timeline.from_dict(data)


def _crop_base(base: dict, start: int, end: int, duration_frames: int) -> dict:
    """源片这一段怎么裁。有 clips 就裁片段表，老工程还是原来的 in_frame/out_frame。"""
    if not base.get("clips"):
        base_in = int(base.get("in_frame", 0) or 0)
        return {**base, "in_frame": base_in + start, "out_frame": base_in + end}
    cropped = crop_clips(clips_of(base, duration_frames), start, end)
    return {**base, "clips": [clip.to_dict() for clip in cropped]}


def _as_int(value, label: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise SegmentError(f"{label}必须是帧号") from exc


def _crop_brolls(items: list[dict], start: int, end: int) -> list[dict]:
    out = []
    for raw in items:
        begin = int(raw["start_frame"])
        finish = int(raw["end_frame"])
        if finish <= start or begin >= end:
            continue
        cut = max(begin, start)
        offset = cut - begin
        item = deepcopy(raw)
        item["start_frame"] = cut - start
        item["end_frame"] = min(finish, end) - start
        asset = dict(item.get("asset") or {})
        if offset:
            asset["src_in_frame"] = int(asset.get("src_in_frame", 0) or 0) + offset
            # 从片段中间开始时，原来的入场转场已经不在片段开头了。
            item["transition_in"] = {}
        if finish > end:
            item["transition_out"] = {}
        item["asset"] = asset
        out.append(item)
    return out


def _crop_subtitles(subtitles: dict, start: int, end: int) -> dict:
    result = deepcopy(subtitles)
    lines = []
    for raw in result.get("lines") or []:
        begin = int(raw["start_frame"])
        finish = int(raw["end_frame"])
        if finish <= start or begin >= end:
            continue
        item = deepcopy(raw)
        item["start_frame"] = max(begin, start) - start
        item["end_frame"] = min(finish, end) - start
        lines.append(item)
    result["lines"] = lines
    return result


def _crop_audio(items: list[dict], start: int, end: int) -> list[dict]:
    out = []
    for raw in items:
        begin = int(raw["start_frame"])
        finish = int(raw["end_frame"])
        if finish <= start or begin >= end:
            continue
        cut = max(begin, start)
        item = deepcopy(raw)
        item["start_frame"] = cut - start
        item["end_frame"] = min(finish, end) - start
        # 从 BGM 中间开始时，素材要往后裁同样的帧数；渲染层用 atrim 的 start。
        item["trim_start_frame"] = (int(raw.get("trim_start_frame", 0) or 0)
                                    + (cut - begin))
        out.append(item)
    return out
