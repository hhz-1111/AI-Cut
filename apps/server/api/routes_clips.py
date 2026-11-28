"""原片剪辑接口：一次事务写回「切点 + 磁吸重排后的片段表 + 字幕重排」。

跟 routes_intervals 一个套路：前端把它算好的最终结果发过来，后端只校验、重排字幕、
落盘。区别是那边管「哪段画面被空镜换掉」，这边管「哪段画面被剪掉」。

成片帧号永久固定（见 domain/timeline/clips.py 的说明），所以这里只改三样东西：
  · base.clips      切点
  · duration_frames 成片变短了
  · subtitles.lines 落在片外的行截断/删掉（或按 subtitle_mode=shift 一起前移）

磁吸关（片段之间留空）二期不支持：**直接 400 拒绝**，别等到渲染才炸。
"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..domain.render.assets import AssetNotFound
from ..domain.subtitle.subtitle_plan import reflow_lines
from ..domain.timeline import Timeline
from ..domain.timeline.clips import (
    Clip,
    ClipError,
    ClipGapError,
    check_clips,
    check_source_bounds,
    clamp_ranges_to_duration,
    frames_of,
    removed_ranges,
)
from ..domain.timeline.fps_convert import project_fps_of, scale_frame, source_fps_of
from . import apply_support

router = APIRouter()


class ClipRequest(BaseModel):
    """一段成片片段。全是工程帧，source_* 和 base.in_frame 同一口径。"""

    timeline_start: int
    timeline_end: int
    source_in: int
    source_out: int


class SaveClipsRequest(BaseModel):
    """剪辑结果全量写回。clips 要是磁吸开之后的样子（从 0 开始、首尾相接）。

    subtitle_mode：
      keep  = 字幕留在原成片帧号上，只有超出新时长的行截断/删掉（默认）；
      shift = 删除区之后的行一起前移（用户点了「一起移」才用）。
    removed_ranges：只在"删完再点一起移"的第二次请求里回传第一次响应给的那份。
    """

    version: int = Field(ge=1)
    clips: list[ClipRequest] = Field(default_factory=list)
    subtitle_mode: Literal["keep", "shift"] = "keep"
    removed_ranges: list[list[int]] | None = None


class SaveClipsResponse(BaseModel):
    version: int
    clips: int
    duration_frames: int
    subtitle_lines: int
    subtitle_dropped: int
    subtitle_not_moved: int
    removed_frames: int
    removed_ranges: list[list[int]]
    warnings: list[str] = Field(default_factory=list)


@router.post("/projects/{project_id}/clips", response_model=SaveClipsResponse,
             responses={400: {"description": "片段之间留了空档（二期只支持磁吸开）"},
                        404: {}, 409: {}, 422: {}}, tags=["render"])
def save_clips(request: Request, project_id: str,
               body: SaveClipsRequest) -> SaveClipsResponse:
    """写回剪辑结果。校验/重排都在落盘前一次做完，中途报错时间轴不会被改一半。"""
    state = request.app.state
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)

    clips, removed, reflowed = _plan_edit(state, timeline, body)
    saved = _save(state, project_id, record, timeline, clips, reflowed, body)

    return SaveClipsResponse(
        version=saved.version,
        clips=len(clips),
        duration_frames=frames_of(clips),
        subtitle_lines=len(reflowed.lines),
        subtitle_dropped=reflowed.dropped,
        subtitle_not_moved=reflowed.not_moved,
        removed_frames=sum(end - start for start, end in removed),
        removed_ranges=[[start, end] for start, end in removed],
        warnings=_warnings(reflowed),
    )


def _plan_edit(state, timeline, body):
    """校验片段 + 算出删了哪些帧 + 重排字幕。都在落盘之前，出错就不动时间轴。"""
    clips = [Clip.from_dict(item.model_dump()) for item in body.clips]
    try:
        check_clips(clips)
        check_source_bounds(clips, _source_total_frames(state, timeline))
        removed = _removed_of(body, timeline, clips)
    except ClipGapError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ClipError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    reflowed = reflow_lines(
        _subtitle_lines(timeline), removed,
        new_duration=frames_of(clips), shift=body.subtitle_mode == "shift")
    return clips, removed, reflowed


def _removed_of(body, timeline, clips) -> list[tuple[int, int]]:
    """这次剪掉了旧成片时间轴上的哪些帧。

    第一次请求自己对比新旧片段表算；「一起移」的第二次请求片段没再变，
    所以要用前端回传的那份 removed_ranges。
    """
    if body.removed_ranges is not None:
        return [(int(start), int(end)) for start, end in body.removed_ranges]
    return removed_ranges(timeline.clips(), clips)


def _subtitle_lines(timeline) -> list[dict]:
    return list((timeline.subtitles or {}).get("lines") or [])


def _warnings(reflowed) -> list[str]:
    if reflowed.not_moved <= 0:
        return []
    return [f"后面 {reflowed.not_moved} 条字幕没跟着移动，要一起前移吗？[一起移]"]


def _save(state, project_id: str, record, timeline, clips, reflowed, body):
    """一次写回：片段表 + 成片时长 + 字幕行 + 越界的空镜/BGM 段。"""
    data = dict(record.timeline)
    duration = frames_of(clips)
    data["base"] = {**(data.get("base") or {}),
                    "clips": [clip.to_dict() for clip in clips]}
    data["duration_frames"] = duration
    data["brolls"] = clamp_ranges_to_duration(data.get("brolls") or [], duration)
    data["audio_tracks"] = clamp_ranges_to_duration(
        data.get("audio_tracks") or [], duration)
    data["subtitles"] = {**(timeline.subtitles or {}), "lines": reflowed.lines}
    return apply_support.save_timeline(state, project_id, data, body.version)


def _source_total_frames(state, timeline) -> int:
    """源片一共多少工程帧 —— 片段不能剪到片子外面去。"""
    asset_id = str((timeline.base or {}).get("asset_id", ""))
    if not asset_id:
        raise HTTPException(status_code=422, detail="这个工程还没有口播原片，没法剪辑")
    try:
        path = state.library_factory([asset_id]).path_of(asset_id)
    except AssetNotFound as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    details = state.probe.details_of(path)
    return scale_frame(details.frame_count, source_fps_of(timeline),
                       project_fps_of(timeline))
