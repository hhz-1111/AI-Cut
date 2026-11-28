"""花字样式接口：列表（编辑器面板用）+ 样式预览小图。

列表只读；预览图按"样式 + 示例文字 + 尺寸"栅格一次后缓存，面板直接当缩略图显示。
顺带告诉前端"这台机器能不能画花字"——缺 opencv/字体时界面上要能说清楚，
而不是让用户选了花字却发现没效果。
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ..domain.render.models import HuaziOverlaySpec
router = APIRouter()

#: 面板缩略图是**正方形**（和花字网格的方框一致），字要尽量占满方框，
#: 不然缩略图里只有一小团（280×88 那种宽画布放到方框里只有一半高）
THUMB_CANVAS = (240, 240)
THUMB_TEXT = "花字"
#: 缩略图字高：按正方形画布调到"字宽约占画布 85%"，面板里才看得清
THUMB_INK = 66.0


@router.get("/huazi/styles", tags=["subtitles"])
def list_huazi_styles(request: Request) -> dict:
    """可用的花字样式 + 这台机器能不能画 + 每个样式的预览图地址。"""
    state = request.app.state
    catalog = getattr(state, "huazi_catalog", None)
    factory = getattr(state, "huazi_factory", None)
    available = bool(factory.available()) if factory is not None else False
    reason = "" if available or factory is None else factory.reason()
    styles = catalog.list_options() if catalog is not None else []
    for style in styles:
        style["preview_url"] = f"/api/huazi/preview/{style['id']}.png"
    return {"styles": styles, "available": available, "reason": reason,
            "revision": getattr(state, "huazi_revision", "")}


@router.get("/huazi/preview/{style_id}.png", tags=["subtitles"])
def huazi_preview(style_id: str, request: Request):
    """某套花字的预览小图（面板缩略图）。"""
    factory = getattr(request.app.state, "huazi_factory", None)
    if factory is None or not factory.available():
        raise HTTPException(status_code=503, detail="这台机器画不了花字")
    spec = HuaziOverlaySpec(
        id=f"thumb_{style_id}", style_id=style_id, text=THUMB_TEXT,
        start_frame=0, end_frame=1, ink_height=THUMB_INK,
        x=THUMB_CANVAS[0] // 2, y=THUMB_CANVAS[1] // 2 + 2,
        canvas_w=THUMB_CANVAS[0], canvas_h=THUMB_CANVAS[1])
    path = factory(spec)
    if path is None:
        raise HTTPException(status_code=503, detail="花字画不出来（字体或依赖缺失）")
    return FileResponse(path, media_type="image/png")
