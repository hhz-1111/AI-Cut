"""接口层共用的小工具：取仓库、读工程、把领域错误翻成 404。

单独放一个文件，是因为出片、导出、工程 CRUD 都要用这几样；
各写一份迟早会有一处忘了翻状态码。
"""

from fastapi import HTTPException, Request, status

from ..domain.project import ProjectNotFound, ProjectRepository


def repository_of(request: Request) -> ProjectRepository:
    """仓库是启动时装配进 app.state 的，接口按需取。"""
    return request.app.state.repository


def load_record(request: Request, project_id: str):
    """读工程；不存在就给 404 的人话。"""
    try:
        return repository_of(request).get(project_id)
    except ProjectNotFound as exc:
        raise not_found(exc) from exc


def not_found(exc: ProjectNotFound) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
