"""整行特效的预览帧：前端按时间取烘焙好的 PNG。

和花字动画帧一个套路：出片用 qtrle mov，预览用同一批 PNG。
key 是烘焙缓存目录名（16 位 hex），文件不在说明预览还没烘到那一行。

⚠️ `still.png` 路由必须写在 `{index}.png` 前面：FastAPI 按注册顺序匹配，
否则 `still.png` 会先撞上 int 参数、直接 422。
"""

import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

router = APIRouter()

KEY_PATTERN = re.compile(r"^[0-9a-f]{16}$")
FRAME_PATTERN = "frame_%04d.png"
CACHE_HEADER = {"Cache-Control": "private, max-age=86400"}


@router.get("/subtitles/effect/frames/{key}/still.png", tags=["subtitles"])
def effect_still(key: str, request: Request):
    if not KEY_PATTERN.match(key):
        raise HTTPException(status_code=404, detail="没有这张定格图（缓存 key 不认识）")
    path = _cache_root(request) / key / "still.png"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="定格图还没生成，刷新一下预览再试")
    return FileResponse(path, media_type="image/png", headers=CACHE_HEADER)


@router.get("/subtitles/effect/frames/{key}/{index}.png", tags=["subtitles"])
def effect_frame(key: str, index: int, request: Request):
    if not KEY_PATTERN.match(key):
        raise HTTPException(status_code=404, detail="没有这一帧（缓存 key 不认识）")
    path = _cache_root(request) / key / "frames" / (FRAME_PATTERN % index)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="这一帧还没生成，刷新一下预览再试")
    return FileResponse(path, media_type="image/png", headers=CACHE_HEADER)


def _cache_root(request: Request):
    config = getattr(request.app.state, "config", None)
    root = getattr(config, "effect_cache_dir", None)
    if root is None:
        raise HTTPException(status_code=503, detail="这台机器没有配整行特效缓存目录")
    return root
