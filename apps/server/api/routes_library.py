"""素材库页面：总览（项目/分类统计）和分页查询（搜索/筛选/排序）。

数据拼装在 library_pages，筛选排序在 domain；这里只把 query 参数转成 MaterialQuery。
"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from ..domain.video.library import MaterialQuery, overview_of, page_of
from .library_pages import collect_rows, find_entry, material_row
from .schemas_library import LibraryOverview, MaterialItem, MaterialPage

router = APIRouter()

SORT = Literal["added", "added_asc", "name", "name_desc", "duration", "used", "recommended"]


@router.get("/library", response_model=LibraryOverview, tags=["library"])
def library_overview(request: Request) -> LibraryOverview:
    """老板块：项目配置 + 磁盘统计 + 画像缓存，一次给全。"""
    state = request.app.state
    rows = collect_rows(state)
    return LibraryOverview(**overview_of(rows, state.config.projects))


@router.get("/library/materials", response_model=MaterialPage, tags=["library"])
def library_materials(
        request: Request,
        project: str = "", category: str = "", q: str = "", tag: str = "",
        min_frames: int = Query(default=0, ge=0),
        unused: bool = False, profiled: bool | None = None,
        uploader: str = "", exclude: str = "",
        sort: SORT = "added",
        limit: int = Query(default=48, ge=1, le=200),
        offset: int = Query(default=0, ge=0)) -> MaterialPage:
    """素材库网格。facets 跟着这次查询的过滤条件走（见 domain.video.library）。"""
    state = request.app.state
    query = MaterialQuery(
        project=project, category=category, q=q, tag=tag,
        min_frames=min_frames, unused=unused, profiled=profiled, uploader=uploader,
        exclude=exclude, sort=sort, limit=limit, offset=offset)
    return MaterialPage(**page_of(collect_rows(state, exclude), query))


@router.get("/library/materials/meta", response_model=MaterialItem, tags=["library"])
def library_material_meta(request: Request, asset_id: str) -> MaterialItem:
    """单条素材的元数据（重选时段弹窗查总帧/帧率用）。

    asset_id 走进程内的库扫描缓存 + 媒体索引（不扫全库）；找不到给 404 人话。
    """
    state = request.app.state
    entry = find_entry(state, asset_id)
    row = material_row(state, entry)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail=f"素材 {asset_id} 还没有探测信息（可能刚上传或文件被移动），稍后再试")
    return MaterialItem(**row)
