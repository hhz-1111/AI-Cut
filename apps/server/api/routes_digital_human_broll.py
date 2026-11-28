"""数字人 P2 排空镜接口：独立模块，不挂智能换空镜。"""

from fastapi import APIRouter, HTTPException, Request

from ..infra.digital_human.store import TaskNotFoundError
from .digital_human_broll_service import BrollError

router = APIRouter()


def _service(request: Request):
    return request.app.state.digital_human_broll


@router.get("/digital-human/tasks/{task_id}/broll", tags=["digital-human"])
def get_broll(request: Request, task_id: str):
    try:
        return _service(request).view(task_id)
    except Exception as exc:
        raise _http(exc) from exc


@router.post("/digital-human/tasks/{task_id}/broll/plan", tags=["digital-human"])
def plan_broll(request: Request, task_id: str):
    try:
        return _service(request).plan(task_id)
    except Exception as exc:
        raise _http(exc) from exc


@router.post("/digital-human/tasks/{task_id}/broll/apply", tags=["digital-human"])
def apply_broll(request: Request, task_id: str):
    try:
        return _service(request).apply(task_id)
    except Exception as exc:
        raise _http(exc) from exc


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, TaskNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, BrollError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))
