from dataclasses import replace
"""新建空镜分类：唯一会改 config/projects.json 的接口。

写文件、建目录在 infra；重名/斜杠/思路词表的判断在 domain。
写完热更新 app.state.config（AppConfig 是 frozen，用 replace 换一份）。
"""

from dataclasses import replace

from fastapi import APIRouter, HTTPException, Query, Request

from ..domain.video.project import CatalogWriteError
from .library_ops import LibraryOpError, delete_category
from .schemas_library import (
    CategoryCreateRequest,
    CategoryCreated,
    CategoryDeleted,
    ProjectCreateRequest,
    ProjectCreated,
)

router = APIRouter()


@router.post("/catalog/categories", response_model=CategoryCreated, tags=["library"])
def create_category(request: Request, body: CategoryCreateRequest) -> CategoryCreated:
    state = request.app.state
    try:
        catalog, category = state.catalog.add_category(
            body.project, body.name, note=body.note)
    except CatalogWriteError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # 下一个请求开始就用新目录：列表/配镜都从 app.state.config 取
    state.config = replace(state.config, projects=catalog)
    return CategoryCreated(project=body.project, category=category)


@router.delete("/catalog/categories", response_model=CategoryDeleted, tags=["library"])
def remove_category(request: Request, project: str = Query(...),
                    name: str = Query(...)) -> CategoryDeleted:
    """删分类：里面的素材先全进回收站（能救回来），再删分类本身。"""
    try:
        result = delete_category(request.app.state, project, name)
    except LibraryOpError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return CategoryDeleted(**result)


@router.post("/catalog/projects", response_model=ProjectCreated,
             status_code=201, tags=["library"])
def create_project(request: Request, body: ProjectCreateRequest) -> ProjectCreated:
    """新建素材库项目（一门课）。分类可以照现有项目整套抄 —— 那就是模板。"""
    state = request.app.state
    try:
        catalog = state.catalog.add_project(body.id, body.teacher,
                                            body.keywords, body.template)
    except CatalogWriteError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    state.config = replace(state.config, projects=catalog)
    found = catalog.by_id(body.id)
    return ProjectCreated(project=body.id,
                          categories=len(found.category_names) if found else 0)
