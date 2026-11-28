"""给"整行特效字幕"算施工单条目（金粉飘落 / 冰雪飘动）。

纯几何：给字幕行 + 样式 + 画布，算出这一行要烘焙成什么样、从哪一帧开始、
动画多长、文字层用哪种来源。**不碰文件、不碰 ffmpeg**，所以预览接口和出片
用的是同一份数字。

触发条件只有一个：这一行的动画解析出了 `effect`（说明这台机器能烘焙特效）。
不能烘焙时 `effect` 是空串，这些行照旧写 ASS、走旧近似链路，画面不会空白。
"""

from .effect_models import RowEffectSpec


def row_effect_specs(lines, style, canvas: tuple[int, int]) -> list[RowEffectSpec]:
    """挑出走整行特效的行，算出烘焙要用的几何。"""
    from .huazi_layout import huazi_overlay_of  # 延迟导入：两边互相引用（花字也要判特效行）

    specs: list[RowEffectSpec] = []
    for line in lines:
        effect_id = _effect_of(line)
        if not effect_id:
            continue
        line_style = getattr(line, "style", None) or style
        _, _, _, _, x, y = line_style.scaled_values(canvas)
        ink_height = line_style.ink_height_at(canvas)
        animation = line.animation
        specs.append(RowEffectSpec(
            id=f"fx_{line.start_frame}_{len(specs)}",
            effect_id=effect_id,
            text=line.text,
            start_frame=line.start_frame,
            end_frame=line.end_frame,
            anim_frames=int(animation.frames or 0),
            canvas_w=canvas[0],
            canvas_h=canvas[1],
            style=line_style,
            x=x,
            y=y,
            ink_height=ink_height,
            huazi=huazi_overlay_of(line, style, canvas),
            highlight=tuple(getattr(line, "highlight", ()) or ()),
        ))
    return specs


def has_row_effect(line) -> bool:
    """这一行是不是要走整行特效。多个模块判断 ASS 摘除条件时共用这一份。"""
    return bool(_effect_of(line))


def _effect_of(line) -> str:
    animation = getattr(line, "animation", None)
    if animation is None or animation.is_none:
        return ""
    return str(getattr(animation, "effect", "") or "")
