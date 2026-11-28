"""接口本体。

规矩（AGENTS.md §2.4）：**只做参数校验和转发，不写业务逻辑**。
所以这里除了"把 domain 的报错翻成 HTTP 状态码"，不该有别的东西。

状态码约定：
  404  工程不存在
  409  版本冲突（乐观锁），响应里带服务端版本号
  400  参数对但业务上不成立（比如标题空）
"""


from fastapi import APIRouter, HTTPException, Request, status

from ..domain.project import ProjectNotFound, VersionConflict
from ..domain.project.models import KIND_CHOICES
from ..domain.render.assets import AssetNotFound, AssetWrongKind
from ..domain.render.rules import TimelineToPlanError
from ..domain.render.sources import apply_source
from ..domain.timeline import Timeline
from ..infra.project import cache_gc
from ..infra.project import manifest as draft_manifest
from ..infra.project import history
from ..infra.video.plan_cache import forget_last
from .deps import load_record as _load, not_found as _not_found, repository_of
from .schemas import API_VERSION, ConflictResponse, CreateProjectRequest, HealthResponse, ProjectDetail, ProjectSummary, RenameProjectRequest, SaveTimelineRequest, SaveTimelineResponse, SetSourceRequest, TimelineResponse

router = APIRouter()

@router.get("/system/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    return HealthResponse(version=API_VERSION)

@router.get("/projects", response_model=list[ProjectSummary], tags=["projects"])
def list_projects(request: Request, kind: str | None = None) -> list[ProjectSummary]:
    """工程列表。不传 kind = 全部（旧行为）；传了就只列这一类工程。"""
    if kind is not None and kind not in KIND_CHOICES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"工程类型不认识：「{kind}」，只能是「{'」「'.join(KIND_CHOICES)}」",
        )
    records = repository_of(request).list_all(kind or "")
    return [ProjectSummary.of(record) for record in records]

@router.post("/projects", response_model=ProjectDetail,
             status_code=status.HTTP_201_CREATED, tags=["projects"])
def create_project(request: Request, body: CreateProjectRequest) -> ProjectDetail:
    record = repository_of(request).create(body.title, body.timeline, kind=body.kind)
    return ProjectDetail.of(record)

@router.get("/projects/{project_id}", response_model=ProjectDetail, tags=["projects"])
def get_project(request: Request, project_id: str) -> ProjectDetail:
    record = _load(request, project_id)
    return ProjectDetail.of(record)

@router.patch("/projects/{project_id}/timeline", response_model=SaveTimelineResponse,
              responses={404: {}, 409: {"model": ConflictResponse}}, tags=["projects"])
def save_timeline(request: Request, project_id: str,
                  body: SaveTimelineRequest) -> SaveTimelineResponse:
    """保存时间轴。别人改过的话报冲突，不覆盖别人的活。"""
    try:
        record = repository_of(request).save_timeline(project_id, body.timeline, body.version)
    except ProjectNotFound as exc:
        raise _not_found(exc) from exc
    except VersionConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=ConflictResponse(error=str(exc), server_version=exc.server_version).model_dump(),
        ) from exc

    return SaveTimelineResponse(version=record.version)

@router.patch("/projects/{project_id}/title", response_model=ProjectSummary,
              responses={404: {}}, tags=["projects"])
def rename_project(request: Request, project_id: str,
                   body: RenameProjectRequest) -> ProjectSummary:
    """改工程标题（首页右键重命名用）。不动时间轴、不动版本号。"""
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="工程名字不能为空")
    try:
        record = repository_of(request).rename(project_id, title)
    except ProjectNotFound as exc:
        raise _not_found(exc) from exc
    return ProjectSummary.of(record)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT,
               tags=["projects"])
def delete_project(request: Request, project_id: str) -> None:
    """删工程 = 删它的整个草稿文件夹；缓存按 manifest 引用精确清理。"""
    state = request.app.state
    deleted_manifest = draft_manifest.load(state.config.projects_dir, project_id)
    try:
        repository_of(request).delete(project_id)
    except ProjectNotFound as exc:
        raise _not_found(exc) from exc
    workspace = state.config.library_dir.parent
    forget_last(workspace, project_id)
    cache_gc.prune_deleted(workspace, state.config.projects_dir, deleted_manifest)


@router.post("/projects/{project_id}/source", response_model=TimelineResponse,
             responses={404: {}, 422: {"description": "这条素材当不了源片"}},
             tags=["projects"])
def set_source(request: Request, project_id: str,
               body: SetSourceRequest) -> TimelineResponse:
    """给工程指定源片。顺手把画布、帧率、长度都跟着源片定下来。"""
    record = _load(request, project_id)
    timeline = Timeline.from_dict(record.timeline)
    project = request.app.state.library_factory([body.asset_id])

    try:
        apply_source(timeline, body.asset_id, project, request.app.state.probe,
                     body.start_frame)
    except (TimelineToPlanError, AssetNotFound, AssetWrongKind) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    saved = repository_of(request).save_timeline(project_id, timeline.to_dict(),
                                                 record.version)
    return _timeline_response(saved)

def _timeline_response(record) -> TimelineResponse:
    timeline = record.timeline
    return TimelineResponse(
        version=record.version,
        duration_frames=int(timeline.get("duration_frames", 0)),
        fps=str(timeline.get("fps", "30")),
        canvas=dict(timeline.get("canvas") or {}),
        base=dict(timeline.get("base") or {}),
    )

@router.get("/projects/{project_id}/history", tags=["projects"])
def project_history(request: Request, project_id: str, limit: int = 10) -> list[dict]:
    """最近保存的记录（默认 10 条），给撤销入口用。"""
    _load(request, project_id)
    return history.list_versions(request.app.state.config.projects_dir, project_id, limit)

@router.post("/projects/{project_id}/history/{version}/restore",
             response_model=SaveTimelineResponse, tags=["projects"])
def restore_history(request: Request, project_id: str, version: int) -> SaveTimelineResponse:
    """把某份快照写成新版本（版本号只增不减，避免乐观锁冲突）。"""
    record = _load(request, project_id)
    snapshot = history.load(request.app.state.config.projects_dir, project_id, version)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"第 {version} 版的历史找不到了")
    saved = repository_of(request).save_timeline(project_id, snapshot, record.version)
    return SaveTimelineResponse(version=saved.version)
