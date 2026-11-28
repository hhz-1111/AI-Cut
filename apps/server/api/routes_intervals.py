"""手动编辑器的第二个采纳入口：直接把任意空镜区间写回时间轴。

跟 `apply-plan` 的区别：那个是"AI 计划段 + 有限的手动操作（换素材/跳过/合并）"，
这里是**任意区间**（拖边界、空白处新增、按播放头拆分、合并、删除）。
两者共用同一套落盘/字幕/素材校验，见 apply_support。

为什么不复用 apply-plan：计划段是固定的，用户拖过边界之后就没有"段号"可对应了。
这个接口直接收最终区间，前端算好什么就写什么，后端只负责校验和落盘。
"""

from fastapi import APIRouter, HTTPException, Request

from ..domain.timeline import Timeline
from ..domain.video.intervals import IntervalError, brolls_from_intervals
from . import apply_materials, apply_support, apply_subtitles
from .schemas import ApplyPlanResponse
from .schemas_intervals import SaveBrollIntervalsRequest

router = APIRouter()


@router.post("/projects/{project_id}/broll-intervals",
             response_model=ApplyPlanResponse,
             responses={404: {}, 409: {}, 422: {}}, tags=["match"])
def save_broll_intervals(request: Request, project_id: str,
                         body: SaveBrollIntervalsRequest) -> ApplyPlanResponse:
    """把编辑器里的空镜区间列表写进时间轴。区间为空 = 全部恢复原片画面。"""
    state = request.app.state
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    project = apply_support.film_project(state, timeline, project_id)

    try:
        brolls = brolls_from_intervals(
            [item.model_dump() for item in body.intervals], project,
            timeline.duration_frames)
    except IntervalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    apply_materials.check_interval_materials(state, project, brolls,
                                             float(timeline.fps))
    old_ranges = [(broll.start_frame, broll.end_frame) for broll in timeline.brolls]
    if body.subtitles_restore is not None:
        # 撤销/重做：字幕整份回到那一步的快照，不按 mode 重算（删掉的行只能靠这个复活）
        subtitles, warning = apply_subtitles.restored(body.subtitles_restore), ""
    else:
        subtitles, warning = apply_subtitles.subtitles_for(
            state, timeline, brolls, body.subtitles_mode, old_ranges)

    data = dict(record.timeline)
    data["brolls"] = brolls
    data["subtitles"] = subtitles
    saved = apply_support.save_timeline(state, project_id, data, body.version)

    apply_support.record_reuse(state, timeline, brolls)
    return ApplyPlanResponse(version=saved.version, brolls=len(brolls),
                             subtitle_lines=len(subtitles.get("lines") or []),
                             warnings=[warning] if warning else [])
