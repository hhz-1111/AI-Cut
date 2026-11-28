"""导出界面用的接口：默认设置、角标预览图、导出前预检。

放在单独文件因为 routes.py 已经接近行数上限，而且这几条都是"给导出弹窗用"的，
跟工程 CRUD 不搭界。
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ..domain.timeline import Timeline
from ..infra.folder_browser import FolderBrowseError, list_folder
from ..infra.folder_picker import FolderPickerUnavailable, pick_folder
from .deps import load_record
from .export_support import (
    LOGO_ASSETS,
    WARNING_ASSETS,
    ExportSetupError,
    apply_canvas,
    default_filename,
    default_folder,
    prepare,
    precheck,
)
from .schemas_export import (
    ExportCheckResponse,
    ExportOptionsResponse,
    ExportSettingsBody,
    FolderListing,
    OverlayBox,
    OverlayChoice,
    PickFolderResponse,
)

router = APIRouter()

#: 角标图不会变，让浏览器缓存一会儿；换图后会换 URL 吗？不会 —— 换图请手刷一次。
OVERLAY_CACHE_SECONDS = 3600
OVERLAY_MEDIA_TYPE = "image/png"


@router.get("/projects/{project_id}/export/options",
            response_model=ExportOptionsResponse, tags=["export"])
def export_options(request: Request, project_id: str) -> ExportOptionsResponse:
    """导出弹窗打开时读一次：默认文件夹/文件名、两张警示语、上次用过的设置。"""
    record = load_record(request, project_id)
    config = request.app.state.config
    assets = {asset.key: asset for asset in config.export_overlays}
    logos = [_logo_choice(assets[key]) for key in LOGO_ASSETS if key in assets]
    logo = logos[0] if logos else OverlayChoice(
        key="logo", label="示例品牌 LOGO", preview_url="/api/export/overlay/logo",
        default_on=True)
    last = (record.output or {}).get("settings")
    return ExportOptionsResponse(
        default_folder=default_folder(config, project_id),
        default_filename=default_filename(record),
        logo=logo,
        logo_options=logos,
        warnings=[OverlayChoice(key=key, label=assets[asset].label,
                                preview_url=f"/api/export/overlay/{asset}",
                                box=_box_of(assets[asset]))
                  for key, asset in WARNING_ASSETS if asset in assets],
        default_warning=config.export_default_warning,
        last=last if isinstance(last, dict) else None,
    )


def _logo_choice(asset) -> OverlayChoice:
    return OverlayChoice(
        key=asset.key, label=asset.label,
        preview_url=f"/api/export/overlay/{asset.key}",
        default_on=asset.default_on, box=_box_of(asset))


def _box_of(asset) -> OverlayBox | None:
    if asset is None:
        return None
    x0, y0, x1, y1 = asset.box
    return OverlayBox(x=x0, y=y0, w=x1 - x0, h=y1 - y0)


@router.get("/export/overlay/{key}", tags=["export"])
def export_overlay(request: Request, key: str) -> FileResponse:
    """角标 PNG 本身，给导出弹窗里的小预览用。只认配置里登记过的 key。"""
    assets = {asset.key: asset for asset in request.app.state.config.export_overlays}
    asset = assets.get(str(key or "").strip())
    if asset is None or asset.path is None or not Path(asset.path).is_file():
        raise HTTPException(status_code=404,
                            detail=f"角标图片不在了：{key}。请检查 assets/overlays 目录")

    return FileResponse(
        asset.path, media_type=OVERLAY_MEDIA_TYPE,
        headers={"Cache-Control": f"public, max-age={OVERLAY_CACHE_SECONDS}"})


@router.get("/export/folders", response_model=FolderListing, tags=["export"])
def export_folders(path: str = "") -> FolderListing:
    """导出弹窗里自己画的文件夹浏览器（中文、永远在页面最上层）。

    path 为空先给"盘符 + 桌面/下载/文档"入口，点进去再列子目录。
    """
    try:
        return FolderListing(**list_folder(path))
    except FolderBrowseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/export/pick-folder", response_model=PickFolderResponse, tags=["export"])
def pick_export_folder() -> PickFolderResponse:
    """弹本机文件夹选择框。浏览器拿不到本机绝对路径，只能后端代劳。

    用户取消返回 cancelled=true；这台机器弹不出对话框（无桌面/无 PowerShell）给 503 人话，
    前端会提示改用手填绝对路径。
    """
    try:
        path = pick_folder()
    except FolderPickerUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"{exc}，请手动填绝对路径") from exc
    if not path:
        return PickFolderResponse(cancelled=True)
    return PickFolderResponse(path=path)


@router.post("/projects/{project_id}/export/check",
             response_model=ExportCheckResponse, tags=["export"])
def export_check(request: Request, project_id: str,
                 body: ExportSettingsBody) -> ExportCheckResponse:
    """导出前预检：字幕会不会压到角标/警示语。撞了就说明是哪一条、哪一秒。"""
    record = load_record(request, project_id)
    timeline = Timeline.from_dict(record.timeline)
    try:
        timeline = apply_canvas(timeline, body.canvas_w, body.canvas_h)
        prepared = prepare(request.app.state.config, body.logo, body.warning,
                           logo_key=body.logo_key)
    except ExportSetupError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    problems, warnings = precheck(request.app.state, timeline, prepared.ids)
    return ExportCheckResponse(ok=not problems, problems=problems, warnings=warnings)
