"""素材写入：上传、暂存预识别、移入回收站、回收站列表、恢复。

删除改成"挪进回收站"——素材是用户一条条整理的，误删要能救回来。
旧 DELETE 路径和响应形状保持兼容（只是多了回收站这一层）。

上传改成两段（用户 2026-11-01 定的）：先 `POST /materials/stage` 把文件放暂存区、
由 AI 认出分类建议（人可以在前端改），确认了才 `POST /materials/stage/confirm` 真正入库。
暂存接口挂在 **`/staging/materials`** 这个独立前缀下：`/materials/{asset_id:path}` 是通配路由，
挂在 `/materials/stage/...` 下会被它抢先匹配（缩略图就 404 过）。
"""

from shutil import copyfileobj

from fastapi import (APIRouter, File, Form, HTTPException, Query, Request, UploadFile,
                     status)
from fastapi.responses import FileResponse

from ..domain.video.project import is_material, normalize_category_path
from ..infra.media import LocalLibrary, free_path, safe_filename
from .library_ops import LibraryOpError, move_materials
from .library_pages import entry_at, find_entry, material_row
from .schemas_library import (StagedMaterial, StageConfirmRequest, StageConfirmResult,
                              TrashPage, UploadedMaterial, MaterialMoveRequest,
                              MaterialMoveResult)
from .stage_support import StageError, confirm, default_uploader, stage_one, staged_dict

router = APIRouter()

UPLOAD_FALLBACK = "upload.mp4"


@router.post("/staging/materials", response_model=StagedMaterial,
             status_code=status.HTTP_201_CREATED, tags=["materials"])
def stage_material(request: Request, project: str = Form(...),
                   file: UploadFile = File(...)) -> StagedMaterial:
    """收一条文件到暂存区：抽首帧 + AI 认分类。**确认之前不进素材库。**"""
    try:
        row = stage_one(request.app.state, project, file)
    except StageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return StagedMaterial(**row)


@router.get("/staging/materials", response_model=list[StagedMaterial], tags=["materials"])
def list_staged(request: Request, project: str = Query(default="")) -> list[StagedMaterial]:
    """待确认清单（前端刷新页面之后还能接着确认）。"""
    rows = request.app.state.staging.list(project)
    return [StagedMaterial(**staged_dict(row)) for row in rows]


@router.get("/staging/materials/{staging_id}/thumb", tags=["materials"])
def staged_thumb(request: Request, staging_id: str) -> FileResponse:
    state = request.app.state
    if state.staging.row_of(staging_id) is None:
        raise HTTPException(status_code=404, detail="这条已经不在待确认列表里了")
    target = state.staging.thumb_of(staging_id)
    if not target.is_file():
        raise HTTPException(status_code=404, detail="这条还没抽出缩略图")
    return FileResponse(target, media_type="image/jpeg")


@router.delete("/staging/materials/{staging_id}", tags=["materials"])
def drop_staged(request: Request, staging_id: str) -> dict:
    """撤掉一条待确认的（文件一起删，没进过素材库）。"""
    if not request.app.state.staging.drop(staging_id):
        raise HTTPException(status_code=404, detail="这条已经不在待确认列表里了")
    return {"dropped": staging_id}


@router.post("/staging/materials/confirm", response_model=StageConfirmResult,
             tags=["materials"])
def confirm_staged(request: Request, body: StageConfirmRequest) -> StageConfirmResult:
    """确认上传：按人改过的分类搬进素材库。"""
    state = request.app.state
    try:
        result = confirm(state, body.project,
                         [(item.staging_id, item.category) for item in body.items],
                         body.uploader)
    except StageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return StageConfirmResult(**result)


@router.post("/materials/upload", response_model=UploadedMaterial,
             status_code=status.HTTP_201_CREATED, tags=["materials"])
def upload_material(request: Request, project: str = Form(...),
                    category: str = Form(...), file: UploadFile = File(...),
                    uploader: str = Form("")) -> UploadedMaterial:
    """旧的一步式上传（保留给脚本/老前端）：直接进 library/<项目>/<分类>/。

    category 可以是分类路径（`利益点/腰腹`），按段校验后拼成多级目录。
    """
    state = request.app.state
    category = _check_category(state.config, project, category)
    uploader = uploader or default_uploader()
    folder = state.config.library_dir / project / category
    folder.mkdir(parents=True, exist_ok=True)
    target = free_path(folder, safe_filename(file.filename or UPLOAD_FALLBACK))
    with target.open("wb") as out:
        copyfileobj(file.file, out)

    entry = entry_at(state, target)
    if entry is None:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="这个文件不是能用的视频，换一个试试")

    state.material_meta.record(entry.asset_id, uploader)
    row = material_row(state, entry)
    if row is None:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="上传了，但读不出视频信息，请检查文件")
    # 读懂画面是慢活（抽 3 帧 + 调模型十几秒），放后台跑：上传接口马上回，
    # 前端去 /materials/profile-status 看「AI 正在理解视频」。详见 material_profile。
    state.profiler.submit([entry])
    return UploadedMaterial(**row, duplicate_of=_duplicate_of(state, entry))


@router.delete("/materials/{asset_id:path}", tags=["materials"])
def trash_material(request: Request, asset_id: str) -> dict:
    """移进回收站（不硬删）。项目/分类目录里登记过的空镜才让删。"""
    state = request.app.state
    entry = find_entry(state, asset_id)
    if not is_material(entry.project, entry.category, state.config.projects):
        raise HTTPException(status_code=422, detail="这不是空镜分类里的素材，不能删")
    meta = state.material_meta.load().get(entry.asset_id) or {}
    state.trash.trash(entry, str(meta.get("uploaded_by", "")),
                      str(meta.get("uploaded_at", "")))
    return {"trashed": asset_id}


@router.get("/library/trash", response_model=TrashPage, tags=["library"])
def list_trash(request: Request) -> TrashPage:
    return TrashPage(items=request.app.state.trash.list())


@router.post("/library/trash/{trash_id}/restore", tags=["library"])
def restore_trash(request: Request, trash_id: str) -> dict:
    """恢复到原相对路径；原位置被占用就加 (2)，不会覆盖别的文件。"""
    state = request.app.state
    item = state.trash.restore(trash_id)
    if item is None:
        raise HTTPException(status_code=404, detail="回收站里没有这条素材（可能已经恢复过了）")
    state.material_meta.record(item["asset_id"], str(item.get("uploaded_by", "")),
                               str(item.get("uploaded_at", "")))
    entry = entry_at(state, state.config.library_dir / item["restored_relative"])
    return {"restored": entry.asset_id if entry else item["asset_id"]}


def _duplicate_of(state, entry) -> str:
    """库里已有同内容文件时，返回原 asset_id（仍然上传成功，不拦）。"""
    info = state.media_index.info_of(entry)
    digest = info.get("content_hash") if info else ""
    for other in LocalLibrary.scan(state.config.library_dir).entries():
        if other.path == entry.path:
            continue
        other_info = state.media_index.info_of(other)
        if other_info and other_info.get("content_hash") == digest:
            return other.asset_id
    return ""


def _check_category(config, project: str, category: str) -> str:
    """校验分类（可以是 `父/子` 路径），返回规整后的路径。

    每一段都按分类名规则校验（不许斜杠），另外禁止 `.`/`..` ——
    这个值会拼成文件夹路径，不能让请求方借它跑到素材库外面去。
    """
    found = config.projects.by_id(project)
    if found is None:
        raise HTTPException(status_code=422, detail=f"没有「{project}」这个项目")
    try:
        path = normalize_category_path(category)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not found.is_category(path):
        raise HTTPException(status_code=422,
                            detail=f"「{project}」下没有「{path}」这个分类")
    return path


@router.post("/materials/move", response_model=MaterialMoveResult, tags=["materials"])
def move_material(request: Request, body: MaterialMoveRequest) -> MaterialMoveResult:
    """把素材挪到另一个分类（可以跨项目）。文件在库里实际换目录。"""
    try:
        result = move_materials(request.app.state, body.asset_ids,
                                body.project, body.category)
    except LibraryOpError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MaterialMoveResult(**result)
