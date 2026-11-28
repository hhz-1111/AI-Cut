"""字幕入场动画的预设列表 + 卡片真实预览条接口。

只读：返回整张预设表（关键帧 + 缓动 + 时长策略）。前端拿它做两件事：
  1. 面板下拉（有哪些动画、默认多长、最长多长）
  2. 预览（普通动画按同一套关键帧算每一帧的样式；金粉/冰雪用烘焙出来的预览条）

为什么放单独文件：`routes_subtitle.py` 已经两百多行，这是新能力，别混进去。
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ..domain.subtitle import AnimationCatalog, AnimationPolicy

router = APIRouter()

#: 动画面板卡片的预览条（`scripts/anim/build_anim_tiles.py` 生成，随仓库）
PREVIEW_DIR = Path(__file__).resolve().parents[3] / "assets" / "anim_previews"
CACHE_HEADER = {"Cache-Control": "private, max-age=86400"}


@router.get("/subtitle-animations", tags=["subtitles"])
def subtitle_animations(request: Request) -> dict:
    """当前可用的字幕入场动画。

    预设表没配（老部署/测试）时返回空表 + 默认策略，前端按"没有动画"处理。
    """
    catalog = getattr(request.app.state, "animation_catalog", None)
    if isinstance(catalog, AnimationCatalog):
        return catalog.to_dict()
    return {"policy": AnimationPolicy().as_dict(), "presets": []}


@router.get("/subtitle-animations/{preset_id}/preview.png", tags=["subtitles"])
def animation_preview(preset_id: str, request: Request):
    """整行特效（金粉/冰雪）卡片的真实预览条：12 帧横排，120×120 一格，透明底。"""
    catalog = getattr(request.app.state, "animation_catalog", None)
    preset = None
    if isinstance(catalog, AnimationCatalog):
        try:
            preset = catalog.get(preset_id)
        except ValueError:
            preset = None
    if preset is None or preset.preview_frames <= 0 or not preset.effect:
        raise HTTPException(status_code=404, detail="这个动画没有真实预览图")
    # 条图按效果 id 命名（gold/snow）：预设和效果的对应关系在 config/text_animations.json
    path = PREVIEW_DIR / f"{preset.effect}.png"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="预览图还没生成（跑 scripts/anim/build_anim_tiles.py --write）")
    return FileResponse(path, media_type="image/png", headers=CACHE_HEADER)
