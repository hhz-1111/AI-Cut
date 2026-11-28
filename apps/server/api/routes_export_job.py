"""一键出片任务接口：提交 job + 前端轮询 `/jobs/{id}`。

和 `/render` 的区别：这条把"写方案 → 重建字幕 → 渲染"合成一个后台任务，
所以前端能看到阶段和帧进度，也不会因为同步请求太久被浏览器/代理掐断。
老 `/render`、`/apply-plan`、`/subtitles/rebuild` 原样保留（契约不变）。
"""

from fastapi import APIRouter, HTTPException, Request, status

from ..domain.project import ProjectNotFound
from .export_job import run_export_job
from .schemas import MatchJobResponse
from .schemas_export import ExportJobRequest

router = APIRouter()


@router.post("/projects/{project_id}/export-job", response_model=MatchJobResponse,
             status_code=status.HTTP_202_ACCEPTED,
             responses={404: {}, 409: {"description": "工程版本变了，别拿旧时间轴出片"}},
             tags=["render"])
def start_export_job(request: Request, project_id: str,
                     body: ExportJobRequest) -> MatchJobResponse:
    """提交一键出片任务。版本对不上当场 409，不白跑一个 job。"""
    state = request.app.state
    try:
        record = state.repository.get(project_id)
    except ProjectNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _check_version(record, body.version)
    job = state.jobs.submit(
        "export",
        lambda progress: run_export_job(state, project_id, body, progress),
        meta={"project_id": project_id})
    return MatchJobResponse(job_id=job.id, status=job.status)


def _check_version(record, version: int | None) -> None:
    if version is None or version == record.version:
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"工程已经被别处改过（现在是第 {record.version} 版，"
               f"你手上是第 {version} 版），请刷新后再导出")
