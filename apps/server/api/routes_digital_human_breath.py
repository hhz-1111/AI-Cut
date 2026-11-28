"""数字人成片的气口接口：独立路由，不挂到智能换空镜。"""

import logging
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..infra.digital_human.store import TaskNotFoundError
from .digital_human_breath_service import BreathError

router = APIRouter()
LOGGER = logging.getLogger(__name__)
MODE = Literal["light", "normal", "strong"]


class AnalyzeBody(BaseModel):
    mode: MODE = "normal"


class ApplyBody(BaseModel):
    mode: MODE | None = None


def _service(request: Request):
    return request.app.state.digital_human_breath


@router.get("/digital-human/tasks/{task_id}/breath", tags=["digital-human"])
def get_breath(request: Request, task_id: str):
    try:
        return _service(request).view(task_id)
    except Exception as exc:
        raise _fail(exc, "view", task_id) from exc


@router.post("/digital-human/tasks/{task_id}/breath/analyze", tags=["digital-human"])
def analyze_breath(request: Request, task_id: str, body: AnalyzeBody):
    try:
        return _service(request).analyze(task_id, body.mode)
    except Exception as exc:
        raise _fail(exc, "analyze", task_id) from exc


@router.post("/digital-human/tasks/{task_id}/breath/apply", tags=["digital-human"])
def apply_breath(request: Request, task_id: str, body: ApplyBody):
    try:
        return _service(request).apply(task_id, body.mode or "")
    except Exception as exc:
        raise _fail(exc, "apply", task_id) from exc


@router.post("/digital-human/tasks/{task_id}/breath/reset", tags=["digital-human"])
def reset_breath(request: Request, task_id: str):
    try:
        return _service(request).reset(task_id)
    except Exception as exc:
        raise _fail(exc, "reset", task_id) from exc


def _fail(exc: Exception, op: str, task_id: str) -> HTTPException:
    """接口兜底：记录诊断信息（任务号/操作/异常类型，不打 key/路径），转成 HTTP 错误。"""
    LOGGER.warning("气口接口异常 op=%s task=%s 异常=%s", op, task_id, type(exc).__name__)
    return _http(exc)


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, TaskNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, BreathError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(
        status_code=500,
        detail=f"气口处理失败（{type(exc).__name__}），稍后重试；反复失败请看后端日志")
