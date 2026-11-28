"""配镜接口：提交后台任务 + 查进度。

配镜要几分钟（逐镜头检测 + 读字幕 + 配镜），同步 HTTP 会一直挂着，浏览器/代理都可能超时。
所以改成：
  POST /projects/{id}/match   立刻返回 job_id（202）
  GET  /jobs/{job_id}         轮询进度；done 时 result 就是分镜计划

真正的活在 `api/matching_pipeline.py`，这里只做参数校验和转发（api 层规矩）。
"""

from fastapi import APIRouter, HTTPException, Request, status

from ..domain.project import ProjectNotFound
from ..infra.jobs import TooManyJobsError
from .matching_pipeline import run_match
from .schemas import JobResponse, MatchJobResponse

router = APIRouter()

#: 用户要求：同时最多 5 条分析（运行中 + 排队）。超过时提交直接给中文提示。
MAX_ANALYSIS_JOBS = 5


@router.post("/projects/{project_id}/match", response_model=MatchJobResponse,
             status_code=status.HTTP_202_ACCEPTED,
             responses={404: {}, 422: {"description": "前置条件没满足（缺素材画像/认不出项目）"},
                        429: {"description": "分析任务排队已满（最多同时 5 条）"}},
             tags=["match"])
def match_project(request: Request, project_id: str, project: str = "") -> MatchJobResponse:
    """提交配镜任务。project 传项目名可跳过自动识别（认不出项目时手动指定）。"""
    state = request.app.state
    _require_project(state, project_id)
    # 关窗口再打开、自动出片页再提交一次，都会对同一个工程重复投配镜。
    # submit_unique 会复用已在跑的任务：不排队、不重复花钱，前端还能接着看进度。
    try:
        job = state.jobs.submit_unique(
            "match", lambda progress: run_match(state, project_id, progress, project),
            meta={"project_id": project_id}, max_unfinished=MAX_ANALYSIS_JOBS)
    except TooManyJobsError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail=str(exc)) from exc
    return MatchJobResponse(job_id=job.id, status=job.status,
                            queue_position=job.queue_position, message=job.message)


@router.get("/jobs/{job_id}", response_model=JobResponse, tags=["jobs"])
def get_job(request: Request, job_id: str) -> JobResponse:
    """查任务进度。done 时 result 里是分镜计划；failed 时 error 是人话。"""
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"任务 {job_id} 不存在（服务重启过？）")
    return JobResponse(**job.to_dict())


def _require_project(state, project_id: str) -> None:
    try:
        state.repository.get(project_id)
    except ProjectNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
