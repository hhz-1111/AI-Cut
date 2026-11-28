"""采纳分镜方案：一次写 brolls + 补字幕 + 记录跨片去重。

为什么不在前端拼时间轴再 PATCH：
  · 手动选的素材要校验（同项目、存在、循环次数不超限）
  · 空镜盖掉的旧字幕要补新的（重影/缺字问题）
  · 写 brolls 和补字幕必须一次成功，不能写一半
  · 采纳后要记进跨片去重历史

这一层只剩"plan 段 → brolls"的编排；读工程、存时间轴、找源片文案、校验素材、
写去重历史都在 `apply_support` / `apply_materials` / `apply_subtitles`，跟
`routes_intervals`（直接写任意区间）共用，别在两处各写一遍。

任务结果在内存里（`JobManager`）。服务重启后拿不到就提示重新拆分 ——
整条计划缓存在磁盘上，重跑会很快。
"""

from fastapi import APIRouter, HTTPException, Request

from ..domain.video.apply_plan import PlanApplyError
from . import apply_flow, apply_support
from .schemas import ApplyPlanRequest, ApplyPlanResponse

router = APIRouter()


@router.post("/projects/{project_id}/apply-plan", response_model=ApplyPlanResponse,
             responses={404: {}, 409: {}, 422: {}}, tags=["match"])
def apply_plan(request: Request, project_id: str,
               body: ApplyPlanRequest) -> ApplyPlanResponse:
    """把某个配镜任务的方案写进时间轴。写 brolls，字幕按 subtitles_mode 重建或保留。"""
    state = request.app.state
    plan = _plan_of(state, state.jobs.get(body.job_id), project_id)
    try:
        result = apply_flow.apply_plan_to_timeline(
            state, project_id, plan, version=body.version,
            overrides=body.overrides, skips=body.skips, merges=body.merges,
            subtitles_mode=body.subtitles_mode)
    except PlanApplyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ApplyPlanResponse(**result)


def _plan_of(state, job, project_id: str) -> dict:
    """拿这个工程要采纳的方案：内存里的任务结果 > 磁盘上最近一次配好的方案。"""
    if job is None:
        remembered = apply_support.merged_last_plan(state, project_id)
        if remembered is not None:
            return remembered
        raise HTTPException(status_code=409,
                            detail="这个配镜任务不在了（服务重启过？）请重新拆分，会命中缓存")
    if job.meta.get("project_id") != project_id:
        raise HTTPException(status_code=409, detail="这个任务不是这个工程的")
    if job.status != "done" or not isinstance(job.result, dict):
        raise HTTPException(status_code=409,
                            detail=f"任务还没跑完（{job.status}），跑完再采纳")
    return job.result
