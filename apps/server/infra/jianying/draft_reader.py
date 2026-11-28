"""从解密的剪映草稿里提取字幕样式。

只提取用户点名要的常规几项：**字号、位置、颜色、描边、字体**（外加阴影 ——
剪映的"发光"其实是阴影，不读它就复刻不出那圈光）。

字体动画和花字不提取 —— 它们是 GPU 着色器管线，ASS 复刻不了。

解密那部分在 `draft_crypto.py`（要调 Windows DLL，单独隔离）。

三个坑，都踩过：

1. **样式和位置存在两个地方**，必须拼起来：
   `materials.texts` → 字体/字号/颜色/描边（长什么样）
   `tracks` 里的片段  → 位置/缩放（放在哪）
   只读一处会拿到默认值。
2. **素材顶层的字段比内嵌 content 里的更全**。顶层有
   `text_color` / `border_color` / `border_width` / `shadow_*`，
   而 content 里的 strokes 数组可能只描述一部分（多行、逐字样式时会分叉）。
   所以**优先读顶层**，content 只当兜底。
3. **同一份草稿里每一行的样式可能不同**（重点字换色、换描边色很常见）。
   所以不能要求"全片统一"，要**按样式分组**分别给出来。
"""

from dataclasses import dataclass, field
from pathlib import Path

from .draft_crypto import DraftError, decrypt_draft

__all__ = ["DraftError", "SubtitleStyle", "SubtitleStyleGroup",
           "decrypt_draft", "read_style", "read_styles", "styles_of"]


@dataclass(frozen=True)
class SubtitleStyle:
    """一组字幕的样式。

    `font_size` / `border_width` / `transform_y` 都是**剪映自己的归一化值**，
    不是像素 —— 剪映的值跟渲染像素之间要一次标定。
    原样保留剪映的值，是为了能跟剪映界面对得上话、也能检出"样式变了"。
    """

    font_size: float
    transform_x: float
    transform_y: float
    scale: float
    text_color: str
    border_color: str
    border_width: float
    shadow_distance: float
    shadow_color: str
    shadow_alpha: float
    #: 字间距。剪映面板上那个数字（实测这份草稿是 0.3）。
    #: **行间距在草稿里没有字段**（面板显示的是默认值），所以不提取。
    letter_spacing: float
    font_name: str
    font_path: str
    canvas: tuple[int, int]
    line_count: int


@dataclass
class SubtitleStyleGroup:
    """一份草稿里的一组同样式的字幕（按样式指纹分出来的）。"""

    style: SubtitleStyle
    texts: list[str] = field(default_factory=list)
    first_start_frame: int = 0

    @property
    def sample(self) -> str:
        return self.texts[0] if self.texts else ""


def read_styles(draft_path: Path, install_dir: Path,
                fps: float = 30.0) -> list[SubtitleStyleGroup]:
    """一步到位：解密草稿 + 按样式分组。"""
    return styles_of(decrypt_draft(draft_path, install_dir), fps)


def read_style(draft_path: Path, install_dir: Path) -> SubtitleStyle:
    """只要主要那一种样式（条数最多的）。少数派样式用 read_styles 拿。"""
    groups = read_styles(draft_path, install_dir)
    if not groups:
        raise DraftError("这个草稿里没有文字素材，提不出字幕样式")
    return max(groups, key=lambda g: g.style.line_count).style


def styles_of(draft: dict, fps: float = 30.0) -> list[SubtitleStyleGroup]:
    """把草稿里的字幕按样式分组。

    分组键 = 会影响呈现的那些字段（字号/字色/描边色/描边宽/字体/阴影）。
    不按颜色分，就会把"重点字换色"和正文混成一组，复刻出来用错色。
    """
    texts = ((draft.get("materials") or {}).get("texts")) or []
    if not texts:
        raise DraftError("这个草稿里没有文字素材，提不出字幕样式")

    by_id = {str(item.get("id")): item for item in texts}
    placements = _placements_of(draft, set(by_id))
    if not placements:
        raise DraftError(
            "这个草稿的文字素材没有挂在轨道上，读不到位置。"
            "可能是草稿结构跟预期不同。"
        )

    canvas = _canvas_of(draft)
    groups: dict[tuple, SubtitleStyleGroup] = {}
    for material_id, placement in sorted(placements.items(),
                                         key=lambda kv: kv[1]["start_frame"]):
        looks = _looks_of(by_id[material_id])
        group = groups.setdefault(_fingerprint(looks),
                                  SubtitleStyleGroup(style=_style_of(looks, placement,
                                                                     canvas),
                                                     first_start_frame=placement["start_frame"]))
        group.texts.append(looks["text"])
    return _with_counts(groups.values())


def _fingerprint(looks: dict) -> tuple:
    """样式指纹：这些字段一样就当作同一种样式。"""
    return (looks["size"], looks["color"], looks["border_color"],
            looks["border_width"], looks["font_path"],
            looks["shadow_distance"], looks["shadow_color"])


def _style_of(looks: dict, placement: dict, canvas: tuple[int, int]) -> SubtitleStyle:
    return SubtitleStyle(
        font_size=looks["size"],
        transform_x=placement["transform_x"],
        transform_y=placement["transform_y"],
        scale=placement["scale"],
        text_color=looks["color"],
        border_color=looks["border_color"],
        border_width=looks["border_width"],
        shadow_distance=looks["shadow_distance"],
        shadow_color=looks["shadow_color"],
        shadow_alpha=looks["shadow_alpha"],
        letter_spacing=looks["letter_spacing"],
        font_name=looks["font_name"],
        font_path=looks["font_path"],
        canvas=canvas,
        line_count=0,
    )


def _with_counts(groups) -> list[SubtitleStyleGroup]:
    """回填每组的条数，并按条数从多到少排。"""
    from dataclasses import replace
    out = []
    for group in groups:
        style = replace(group.style, line_count=len(group.texts))
        out.append(SubtitleStyleGroup(style=style, texts=group.texts,
                                      first_start_frame=group.first_start_frame))
    if not out:
        raise DraftError("草稿里的文字素材都没读到样式")
    return sorted(out, key=lambda g: -g.style.line_count)


def _placements_of(draft: dict, known: set[str]) -> dict[str, dict]:
    """从轨道里取每个文字片段的位置、缩放和起始帧。"""
    found: dict[str, dict] = {}
    for track in draft.get("tracks") or []:
        if track.get("type") != "text":
            continue
        for segment in track.get("segments") or []:
            material_id = str(segment.get("material_id", ""))
            if material_id not in known:
                continue
            clip = segment.get("clip") or {}
            transform = clip.get("transform") or {}
            timerange = segment.get("target_timerange") or {}
            start_us = int(timerange.get("start", 0))
            found[material_id] = {
                "transform_x": float(transform.get("x", 0.0)),
                "transform_y": float(transform.get("y", 0.0)),
                "scale": float((clip.get("scale") or {}).get("x", 1.0)),
                # 微秒 → 帧号（草稿时间全是微秒）
                "start_frame": round(start_us / 1_000_000 * 30),
                "start_us": start_us,
            }
    return found


def _looks_of(item: dict) -> dict:
    """从一条文字素材取出"长什么样"。

    **优先读素材顶层字段** —— 它比内嵌 content 里的更全。
    content 只用来兜底（顶层缺失时）。
    """
    payload = _json_field(item.get("content"))
    first = (payload.get("styles") or [{}])[0]
    fill = ((first.get("fill") or {}).get("content") or {}).get("solid") or {}
    stroke = (first.get("strokes") or [{}])[0]
    stroke_solid = (stroke.get("content") or {}).get("solid") or {}
    font = first.get("font") or {}

    font_path = str(item.get("font_path") or font.get("path") or "")
    color = item.get("text_color") or _hex_of(fill.get("color"))
    border = item.get("border_color") or _hex_of(stroke_solid.get("color"))
    width = item.get("border_width")
    if width is None:
        width = stroke.get("width", 0.0)

    return {
        "text": str(payload.get("text") or item.get("recognize_text") or ""),
        "size": float(item.get("font_size") or first.get("size") or 0.0),
        "color": _normalize_hex(color),
        "border_color": _normalize_hex(border),
        "border_width": float(width),
        "shadow_distance": float(item.get("shadow_distance") or 0.0),
        "shadow_color": _normalize_hex(item.get("shadow_color") or "#000000"),
        "shadow_alpha": float(item.get("shadow_alpha") or 0.0),
        "letter_spacing": float(item.get("letter_spacing") or 0.0),
        "font_name": Path(font_path).stem or "(未知字体)",
        "font_path": font_path,
    }


def _normalize_hex(value) -> str:
    """剪映的颜色有时是 '#ff1837' 有时是 '#FF1837'，统一成大写。"""
    text = str(value or "").strip()
    if text.startswith("#") and len(text) == 7:
        return text.upper()
    return _hex_of(value)


def _json_field(value) -> dict:
    import json
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _hex_of(color) -> str:
    """剪映的颜色是 [0~1, 0~1, 0~1]，转成 #RRGGBB。"""
    if not isinstance(color, (list, tuple)) or len(color) < 3:
        return "#FFFFFF"
    parts = [max(0, min(255, round(float(c) * 255))) for c in color[:3]]
    return "#%02X%02X%02X" % tuple(parts)


def _canvas_of(draft: dict) -> tuple[int, int]:
    canvas = draft.get("canvas_config") or {}
    return int(canvas.get("width") or 0), int(canvas.get("height") or 0)
