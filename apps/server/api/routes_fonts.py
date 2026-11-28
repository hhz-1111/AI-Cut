"""字体接口：编辑器样式面板的字体下拉列表 + 字体文件预览。

名字要分两层（用户看的 / libass 认的），前端不能自己猜 ——
猜错时 libass 会安静地退回系统字体，出片字体不对还不报错（见 fonts.py 注释）。

浏览器预览还必须拿到**字体文件本身**：只给内部名，`@font-face` 加载不到，
预览就会用系统字体，跟出片完全不是一套字（用户实测反馈过）。
所以这里单开一个文件接口，只认登记表（allowlist）里的字体。
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ..domain.subtitle import available_fonts, selectable_fonts
from .schemas_fonts import FontChoiceResponse

router = APIRouter()

#: 字体文件的 MIME。浏览器 @font-face 靠它决定要不要加载。
FONT_MEDIA_TYPES = {".otf": "font/otf", ".ttf": "font/ttf"}

#: 字体文件不会变，让浏览器长期缓存（1 年）。换字体时文件名不变也没关系，
#: 强制刷新一次即可；前端按 label 加载，不参与出片流程的版本判断。
FONT_CACHE_SECONDS = 365 * 24 * 3600


@router.get("/fonts", response_model=list[FontChoiceResponse], tags=["fonts"])
def list_fonts(request: Request) -> list[FontChoiceResponse]:
    """所有可用字体。默认字体是列表里的「特黑体」，跟剪映一致。

    按 `fonts_dir` 里实际存在文件过滤：安装包只带 OPPO H 等少数文件时，
    下拉里不该出现选了会静默回落成默认字体的选项。
    """
    return [FontChoiceResponse(label=item.label, internal=item.internal,
                               note=item.note)
            for item in _visible_choices(request.app.state.config)]


def _visible_choices(config) -> list:
    """登记表里、且字体文件确实存在的选项；目录不可读时退回完整登记表。"""
    choices = selectable_fonts()
    fonts_dir = getattr(config, "fonts_dir", None)
    if not fonts_dir:
        return choices
    root = Path(fonts_dir)
    if not root.is_dir():
        return choices
    visible = [item for item in choices
               if item.file and (root / item.file).is_file()]
    return visible or choices


@router.get("/fonts/file", tags=["fonts"])
def get_font_file(request: Request, label: str) -> FileResponse:
    """按字体 label 返回字体文件本身，给浏览器预览的 @font-face 用。"""
    choice = _choice_of(label)
    target = _font_path(request.app.state.config.fonts_dir, choice.file)
    media_type = FONT_MEDIA_TYPES.get(target.suffix.lower(),
                                      "application/octet-stream")
    return FileResponse(
        target, media_type=media_type,
        headers={"Cache-Control": f"public, max-age={FONT_CACHE_SECONDS}"})


def _choice_of(label: str):
    """label 必须在登记表里 —— 它同时就是 allowlist，不在表里一律 404。

    这里用完整登记表而不是 UI 列表：老工程可能还存着字由那批字体，
    预览文件得能取到（老 label 的别名也认），不能因为下拉收窄就预览不了。
    """
    text = str(label or "").strip()
    for choice in available_fonts():
        if choice.label == text or text in choice.aliases:
            return choice
    raise HTTPException(status_code=404, detail=f"没有「{text}」这个字体")


def _font_path(fonts_dir, relative: str) -> Path:
    """再把一道关：文件必须真的落在 fonts_dir 里面，不暴露目录。"""
    if not relative or fonts_dir is None:
        raise _missing()
    folder = Path(fonts_dir).resolve()
    target = (folder / relative).resolve()
    if not target.is_relative_to(folder) or not target.is_file():
        raise _missing()
    return target


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail="字体文件不在了，请检查 assets/fonts 目录")
