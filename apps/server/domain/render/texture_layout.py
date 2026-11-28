"""给"剪映粒子贴图"字幕行算叠放位置（预览和出片共用一份几何）。

之前这段逻辑只在 `plan_from_timeline` 里，做预览时又抄一遍很容易对不上，
所以抽成纯函数：给字幕行 + 样式 + 画布，返回每行贴图的 box 和帧范围。
"""

from dataclasses import dataclass

from ..subtitle.text_width import char_ratio

from .effect_layout import has_row_effect

#: 剪映 Lua 里贴图相对文字宽度的放大倍数
@dataclass(frozen=True)
class TexturePlacement:
    """一行字幕的粒子贴图位置（画布像素）。"""

    texture: str
    pattern: str
    sequence_frames: int
    start_frame: int
    end_frame: int
    x: int
    y: int
    width: int
    height: int
    blur: float = 0.0


def texture_placements(lines, style, canvas: tuple[int, int], catalog) -> list[TexturePlacement]:
    """挑出带贴图的字幕行，算每行的贴图 box。"""
    if catalog is None or catalog.is_empty:
        return []
    placements: list[TexturePlacement] = []
    for line in lines:
        if _has_row_effect(line):
            continue   # 粒子已经在整行特效层里了，别再单独叠一张
        preset = catalog.resolve(line.animation) if getattr(line, "animation", None) else None
        texture = None if preset is None else preset.texture
        if texture is None:
            continue
        line_style = getattr(line, "style", None) or style
        ink = line_style.ink_height_at(canvas)
        text_width = sum(char_ratio(ch) for ch in line.text) * ink * line_style.width_scale
        width = max(ink, round(text_width * texture.scale))
        height = max(ink, round(width / max(texture.aspect, 0.1)))
        values = line_style.scaled_values(canvas)
        cx, cy = values[4], values[5]
        x = round(cx - width / 2 + width * texture.offset_x)
        y = round(cy - height / 2 + height * texture.offset_y)
        x = max(-width // 2, min(canvas[0] - width // 2, x))
        y = max(-height // 2, min(canvas[1] - height // 2, y))
        frames = int(getattr(line.animation, "frames", 0) or 0)
        placements.append(TexturePlacement(
            texture=texture.name, pattern=texture.pattern,
            sequence_frames=texture.frames,
            start_frame=line.start_frame, end_frame=line.start_frame + frames,
            x=x, y=y, width=width, height=height,
            blur=texture.blur))
    return placements


def _has_row_effect(line) -> bool:
    return has_row_effect(line)
