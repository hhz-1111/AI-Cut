"""从时间轴的字幕行算出"随行的叠加件"：粒子贴图、花字、整行特效。

为什么单独一个模块：这几件事都要"先按和出片一样的规则把字幕行算出来"
（样式 + 动画解析 + 花字解析），再做几何。放在 `plan_from_timeline` 里会让那个
文件既管素材/输入下标又管字幕叠加，早就超 300 行了（AGENTS.md §2.2）。

纯计算：不碰文件、不碰 ffmpeg，所以预览接口也能直接调。
"""

from .effect_layout import row_effect_specs as place_row_effects
from .huazi_layout import huazi_overlays as place_huazi_overlays
from .models import HuaziOverlaySpec, TextureOverlaySpec
from .rules import PlanWarning
from .subtitle_animation import animation_of
from .subtitle_huazi import huazi_of
from .subtitle_track import subtitle_lines_of, subtitle_style
from .texture_layout import texture_placements


def lines_for_overlays(timeline, canvas, warnings: list[PlanWarning],
                       style_template=None, animation_catalog=None,
                       huazi_catalog=None, effects_usable: bool = False,
                       effect_skip: frozenset | None = None):
    """按出片规则把字幕行算出来（顺便带回样式，几何要用）。"""
    style = subtitle_style(timeline, canvas, style_template, warnings)
    resolve = animation_of(timeline.subtitles or {}, animation_catalog,
                           getattr(timeline, "fps", None), warnings,
                           effects_usable=effects_usable,
                           effect_skip=effect_skip)
    resolve_huazi = huazi_of(huazi_catalog, warnings)
    lines = subtitle_lines_of(timeline, style, canvas, warnings,
                              animation_resolver=resolve,
                              huazi_resolver=resolve_huazi)
    return lines, style


def texture_specs(lines, style, canvas, catalog) -> list[TextureOverlaySpec]:
    """金粉/冰雪这类"剪映粒子序列贴图"的叠放位置（按字幕行动画算）。"""
    if catalog is None or catalog.is_empty:
        return []
    return [
        TextureOverlaySpec(
            id=f"tex_{item.start_frame}_{index}", texture=item.texture,
            pattern=item.pattern, sequence_frames=item.sequence_frames,
            start_frame=item.start_frame, end_frame=item.end_frame,
            x=item.x, y=item.y, width=item.width, height=item.height,
            blur=item.blur)
        for index, item in enumerate(texture_placements(lines, style, canvas, catalog))
    ]


def huazi_specs(lines, style, canvas, catalog, advance_of=None) -> list[HuaziOverlaySpec]:
    """花字行的整画布 PNG 条目（样式表为空 = 不加花字）。"""
    if catalog is None or catalog.is_empty:
        return []
    return place_huazi_overlays(lines, style, canvas, advance_of)


def row_effect_specs_of(lines, style, canvas):
    """走整行特效的行（金粉/冰雪）→ 烘焙施工单条目。"""
    return place_row_effects(lines, style, canvas)


def overlays_of(timeline, canvas, style_template, animation_catalog,
                huazi_catalog, effects_usable: bool = False,
                effect_skip=None, advance_of=None) -> dict:
    """字幕的三种叠加件一次算完（贴图 / 花字 / 整行特效）。

    施工单要它们三个，还要保持"同一份字幕行"；一个入口算一次，免得各算各的。
    """
    lines, style = lines_for_overlays(
        timeline, canvas, [], style_template, animation_catalog,
        huazi_catalog, effects_usable=effects_usable, effect_skip=effect_skip)
    return {
        "texture": texture_specs(lines, style, canvas, animation_catalog),
        "huazi": huazi_specs(lines, style, canvas, huazi_catalog, advance_of),
        "row_effect": row_effect_specs_of(lines, style, canvas),
    }
