"""时间轴的字幕 → 一份 ASS 文件（施工单里字幕那一段）。

字幕比其他画面转换多两层东西：
  · 样式有两套来源：工程 `subtitles.style`（新）或全局 StyleTemplate（老工程回退）
  · **逐行覆盖**：原片常是混合样式（黄字 4.5%、白字 5.2%、强调行 6.7%），
    每行的字号/位置/颜色存在 `style_override` 里（见 style_probe）
  · **防出框**：估出每行宽度，超过画布 96% 就缩小该行字号并提醒

生成文件必须是纯副作用：输入只有时间轴（+ 工作目录 / 字体 / 模板），
所以能用假探测单独测，不跑 ffmpeg。
"""

from dataclasses import replace
from pathlib import Path

from ..subtitle import (
    REFERENCE_HEIGHT,
    REFERENCE_WIDTH,
    SubtitleLine,
    SubtitleStyle,
    build,
    fit_width,
)
from ..subtitle.style_spec import centered_x, style_for_render
from ..subtitle.style_template import StyleTemplate
from .assets import FontProvider
from .effect_layout import has_row_effect
from .models import AssSpec
from .rules import PlanWarning
from .subtitle_animation import animation_of
from .subtitle_huazi import huazi_of
from .subtitle_visibility import visible_raw_lines

#: 写进工作目录的字幕文件名。滤镜里只写这个名字，别改成绝对路径。
ASS_NAME = "subtitle.ass"

#: 逐行覆盖认的字段（时间轴 JSON 里的 `style_override`）。
SIZE_FIELD = "size_pct"
FONT_FIELD = "font"
BOLD_FIELD = "bold"
OUTLINE_FIELD = "outline_pct"
SHADOW_FIELD = "shadow_pct"
POSITION_FIELDS = {"position_x": "x", "position_y": "y"}
WIDTH_FIELD = "width_scale"
SPACING_FIELD = "letter_spacing_pct"
LINE_SPACING_FIELD = "line_spacing_pct"
COLOR_FIELDS = {"color": "primary_color", "outline_color": "outline_color"}
BOX_ENABLED_FIELD = "box_enabled"
BOX_COLOR_FIELD = "box_color"
BOX_ALPHA_FIELD = "box_alpha"
BOX_RADIUS_FIELD = "box_radius_pct"
#: 手调标记：`_manual` 是老数据（布尔），`_manual_fields` 是字段级清单；都是内部控制键，解析时忽略
MANUAL_FIELD = "_manual"
MANUAL_FIELDS_KEY = "_manual_fields"
#: 逐行字宽/字距/行距/圆角的允许区间（和字幕样式 spec 同口径，防写坏的值把字拉飞）
WIDTH_RANGE = (0.5, 2.0)
SPACING_RANGE = (-5.0, 10.0)
LINE_SPACING_RANGE = (-20.0, 50.0)
BOX_RADIUS_RANGE = (0.0, 50.0)


def subtitle_spec(timeline, workdir: Path, canvas: tuple[int, int], fps,
                  fonts: FontProvider | None,
                  style_template: StyleTemplate | None,
                  warnings: list[PlanWarning],
                  catalog=None, huazi_catalog=None,
                  effects_usable: bool = False,
                  effect_skip: frozenset | None = None) -> AssSpec | None:
    """生成 ASS 文件并返回施工单里的字幕段；没有字幕就返回 None。

    `catalog` 是动画预设表（`AnimationCatalog`），`huazi_catalog` 是花字样式表。
    不给就都按老行为：不加动画、不加花字。
    **花字行不写进 ASS** —— 它们由花字 PNG 层负责，否则会和 ASS 文字重影。
    **整行特效行也不写进 ASS** —— 文字/辉光/粒子都在烘焙层里。
    """
    style = subtitle_style(timeline, canvas, style_template, warnings)
    resolve = animation_of(timeline.subtitles or {}, catalog, fps, warnings,
                           effects_usable=effects_usable, effect_skip=effect_skip)
    resolve_huazi = huazi_of(huazi_catalog, warnings)
    lines = subtitle_lines_of(timeline, style, canvas, warnings,
                              animation_resolver=resolve,
                              huazi_resolver=resolve_huazi)
    if not lines:
        return None
    _warn_box_with_animation(lines, style, warnings)

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    target = workdir / ASS_NAME
    plain = [line for line in lines
             if line.huazi is None and not _has_row_effect(line)]
    build(plain, style, canvas, fps, catalog=catalog).save(target)

    # 字体必须在生成 ASS 之后、渲染之前拷进去，滤镜里只写相对目录名
    fontsdir = fonts.prepare(workdir) if fonts else ""
    return AssSpec.of(target, fontsdir=fontsdir)


def _warn_box_with_animation(lines, style, warnings) -> None:
    """底框 + 入场动画的组合有个已知限制，要在出片前说清楚。"""
    if style.opaque_box and any(line.animation for line in lines):
        warnings.append(PlanWarning(
            "SUBTITLE_ANIMATION_BOX",
            "字幕开了底框：入场动画只动文字，底框还是整行直接出现"))


def _has_row_effect(line) -> bool:
    """这一行是不是要走整行特效烘焙（金粉/冰雪）。"""
    return has_row_effect(line)


def subtitle_style(timeline, canvas: tuple[int, int],
                   style_template: StyleTemplate | None,
                   warnings: list[PlanWarning]):
    """工程存了样式 spec 就用它；没有就沿用全局模板，老工程的画面一个字都不变。"""
    fallback = (style_template or StyleTemplate()).to_style()
    style, warning = style_for_render(timeline, canvas, fallback)
    if warning:
        warnings.append(PlanWarning("SUBTITLE_STYLE_INVALID", warning))
    return style


def subtitle_lines_of(timeline, base_style: SubtitleStyle | None = None,
                      canvas: tuple[int, int] | None = None,
                      warnings: list[PlanWarning] | None = None,
                      animation_resolver=None, huazi_resolver=None) -> list[SubtitleLine]:
    """时间轴 JSON → 字幕行，逐行样式覆盖 + 防出框。

    base_style/canvas 不给时按工程样式自己推 —— overlay_check 这类老调用方
    只关心文字和起止，不想多传参数。
    `animation_resolver` / `huazi_resolver` 分别是 `subtitle_animation.animation_of()`
    和 `subtitle_huazi.huazi_of()` 的返回值，不给就不加动画 / 不加花字。
    """
    subtitles = timeline.subtitles or {}
    if not subtitles.get("enabled"):
        return []
    warnings = warnings if warnings is not None else []
    canvas = canvas or _canvas_of(timeline)
    if base_style is None:
        base_style, _warning = style_for_render(
            timeline, canvas, StyleTemplate().to_style())
    source = subtitles.get("style_source")
    manual = isinstance(source, dict) and source.get("kind") == "manual"
    lines = [_line_of(raw, base_style, canvas, True,
                      animation_resolver, huazi_resolver, manual)
             for raw in visible_raw_lines(timeline)]
    # 手动调过样式：工程样式说了算，逐行量测的 override 和防出框都不再干预。
    # （否则用户拖字号滑杆永远没反应 —— 每个字段都被 override 盖回去了）
    lines = _drop_effects_for_box(lines, base_style, warnings)
    if manual:
        return lines
    # 防出框只对"量过样式的工程"（自动出片/重建都会写 style_source）启用：
    # 老工程没来源标记时保持原来的渲染行为，不因为这次升级变样。
    if not fit_width.applies(subtitles):
        return lines
    return _fit_widths(lines, base_style, canvas, warnings)


def _drop_effects_for_box(lines, style, warnings) -> list[SubtitleLine]:
    """开了底框就不走整行特效：底框是 ASS 画的，特效行整行不进 ASS，底框会消失。

    与其让底框悄悄没了，不如这几行退回普通动画（文字和底框都在），并说清楚原因。
    """
    if not style.opaque_box:
        return lines
    changed = False
    out = []
    for line in lines:
        animation = line.animation
        if animation is None or not animation.effect:
            out.append(line)
            continue
        out.append(replace(line, animation=replace(animation, effect="")))
        changed = True
    if changed:
        warnings.append(PlanWarning(
            "SUBTITLE_EFFECT_BOX",
            "字幕开了底框：金粉/冰雪会连底框一起盖掉，这次这几行按普通动画出（底框保留）"))
    return out


def _canvas_of(timeline) -> tuple[int, int]:
    raw = getattr(timeline, "canvas", None) or {}
    width = int(raw.get("w") or 1080)
    height = int(raw.get("h") or 1920)
    return (max(width, 1), max(height, 1))


def _line_of(raw: dict, base_style: SubtitleStyle, canvas,
             use_override: bool = True, animation_resolver=None,
             huazi_resolver=None, manual: bool = False) -> SubtitleLine:
    start = int(raw.get("start_frame", 0))
    end = int(raw.get("end_frame", 0))
    animation = (animation_resolver(raw, end - start)
                 if animation_resolver is not None else None)
    huazi = huazi_resolver(raw) if huazi_resolver is not None else None
    override = raw.get("style_override")
    manual_line = isinstance(override, dict) and bool(
        override.get(MANUAL_FIELD) or override.get(MANUAL_FIELDS_KEY))
    if manual:
        override = _manual_override(override)
    elif not manual_line:
        override = _centered_override(override)
    return SubtitleLine(
        start_frame=start,
        end_frame=end,
        text=str(raw.get("text", "")),
        line_id=str(raw.get("id", "")),
        style=_override_style(base_style, override, canvas)
        if use_override else None,
        color=_optional_color(raw.get("color")),
        outline_color=_optional_color(raw.get("outline_color")),
        animation=animation,
        huazi=huazi,
        highlight=_highlight_of(raw.get("highlight"), huazi_resolver),
        huazi_ranges=_huazi_ranges_of(raw.get("highlight"), huazi_resolver),
        manual_style=manual_line,
    )


def _highlight_of(raw, huazi_resolver):
    """逐字颜色覆盖；带 huazi 的段解析成功时标 hidden（ASS 里这些字透明）。"""
    items = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        copied = dict(item)
        if huazi_resolver is not None and copied.get("huazi"):
            style = huazi_resolver(copied)
            if style is not None:
                copied["hidden"] = True
        items.append(copied)
    return tuple(items)


def _huazi_ranges_of(raw, huazi_resolver):
    """选中几个字套的花字：解析成 {start,end,huazi}，解析不了就跳过。"""
    if huazi_resolver is None:
        return ()
    ranges = []
    for item in raw or []:
        if not isinstance(item, dict) or not item.get("huazi"):
            continue
        start, end = int(item.get("start", -1)), int(item.get("end", -1))
        if end <= start:
            continue
        style = huazi_resolver(item)
        if style is not None:
            item_size = item.get("size_pct")
            ranges.append({"start": start, "end": end, "huazi": style,
                           "size_pct": item_size if _is_number(item_size) else None})
    return tuple(ranges)


def _manual_override(override):
    """manual 工程里只保留**用户手调**的字段，量测出来的不再生效。

    前端目前只写 `_manual: true`（没有字段清单），这时把整份 override 当手调 ——
    和前端预览"整行手调都显示"的语义一致，保证预览和成片一样。
    以后前端开始写 `_manual_fields`（字段清单）就按清单精确过滤（审计 P1-3）。
    """
    if not isinstance(override, dict):
        return None
    fields = override.get(MANUAL_FIELDS_KEY)
    if isinstance(fields, (list, tuple, set)):
        allowed = {str(item) for item in fields}
        kept = {key: value for key, value in override.items() if key in allowed}
    elif override.get(MANUAL_FIELD):
        kept = dict(override)
    else:
        return None
    return kept or None


def _centered_override(override):
    """量出来的逐行位置：离画布中心够近就归中（手动样式走 `_manual_override`，不动）。"""
    if not isinstance(override, dict):
        return None
    value = override.get("position_x")
    if not _is_number(value):
        return override
    return {**override, "position_x": centered_x(float(value))}


def _override_style(base: SubtitleStyle, override, canvas) -> SubtitleStyle | None:
    """把一行 `style_override` 并进基础样式；没给/写坏就返回 None（不改）。"""
    if not isinstance(override, dict) or not override:
        return None
    kwargs: dict = {}
    _override_text(kwargs, override)
    _override_box(kwargs, override, base)
    if not kwargs:
        return None
    try:
        return replace(base, **kwargs)
    except (TypeError, ValueError):
        return None


def _override_text(kwargs: dict, override: dict) -> None:
    """字号/字宽/字距/行距/位置/字体/粗体/颜色/描边/阴影。"""
    size = override.get(SIZE_FIELD)
    if _is_number(size):
        kwargs["size"] = float(size) / 100 * REFERENCE_HEIGHT
    width = override.get(WIDTH_FIELD)
    if _is_number(width):
        kwargs["width_scale"] = _clamp(float(width), WIDTH_RANGE)
    for field, attribute, limits in (
        (SPACING_FIELD, "letter_spacing", SPACING_RANGE),
        (LINE_SPACING_FIELD, "line_spacing", LINE_SPACING_RANGE),
    ):
        value = override.get(field)
        if _is_number(value):
            kwargs[attribute] = _clamp(float(value), limits) / 100 * REFERENCE_HEIGHT
    for field, attribute in POSITION_FIELDS.items():
        value = override.get(field)
        if _is_number(value):
            kwargs[attribute] = float(value) * (REFERENCE_WIDTH if attribute == "x"
                                                else REFERENCE_HEIGHT)
    font = str(override.get(FONT_FIELD, "")).strip()
    if font:
        kwargs["font"] = font
    bold = override.get(BOLD_FIELD)
    if isinstance(bold, bool):
        kwargs["bold"] = bold
    for field, attribute in COLOR_FIELDS.items():
        color = _optional_color(override.get(field))
        if color:
            kwargs[attribute] = color
    for field, attribute in ((OUTLINE_FIELD, "outline_width"),
                             (SHADOW_FIELD, "shadow_depth")):
        value = override.get(field)
        if _is_number(value):
            kwargs[attribute] = max(float(value), 0.0) / 100 * REFERENCE_HEIGHT


def _override_box(kwargs: dict, override: dict, base: SubtitleStyle) -> None:
    """底框开关/颜色/透明度/圆角。

    圆角在 spec 里是"占字墨迹高的百分比"，这里换算成 SubtitleStyle 的基准像素；
    字号如果同时被改，按改后的字号算（和 Style 行同一个口径）。
    """
    enabled = override.get(BOX_ENABLED_FIELD)
    if isinstance(enabled, bool):
        kwargs["opaque_box"] = enabled
    color = _optional_color(override.get(BOX_COLOR_FIELD))
    if color:
        kwargs["box_color"] = color
    alpha = override.get(BOX_ALPHA_FIELD)
    if _is_number(alpha):
        kwargs["box_alpha"] = int(round(_clamp(float(alpha), (0.0, 255.0))))
    radius = override.get(BOX_RADIUS_FIELD)
    if _is_number(radius):
        ink_height = kwargs.get("size", base.size)
        kwargs["box_radius"] = (_clamp(float(radius), BOX_RADIUS_RANGE)
                                / 100 * ink_height)


def _fit_widths(lines: list[SubtitleLine], base_style: SubtitleStyle,
                canvas: tuple[int, int],
                warnings: list[PlanWarning]) -> list[SubtitleLine]:
    """逐行估宽度，超过画布九成就缩该行字号并提醒（缩字规则见 `fit_width`）。"""
    fitted: list[SubtitleLine] = []
    for index, line in enumerate(lines):
        # 用户手调过这一行的样式：字号/位置以用户为准，自动缩字不许把它改回去。
        if line.manual_style:
            fitted.append(line)
            continue
        style = line.style or base_style
        width = fit_width.estimated_width(line.text, style, canvas)
        fitted_line, ratio = fit_width.fitted_line(line, base_style, canvas)
        if ratio < 1.0:
            limit = canvas[0] * fit_width.MAX_WIDTH_RATIO
            warnings.append(PlanWarning(
                "SUBTITLE_TOO_WIDE",
                f"第 {index + 1} 条字幕太宽（估算 {width:.0f}px，超过画布 {limit:.0f}px），"
                f"字号已缩小 {round((1 - ratio) * 100)}%"))
        fitted.append(fitted_line)
    return fitted


def _clamp(value: float, limits: tuple[float, float]) -> float:
    return min(max(value, limits[0]), limits[1])


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _optional_color(value) -> str | None:
    """时间轴 JSON 里的颜色字段。没给或写坏就当"不覆盖"。"""
    text = str(value or "").strip()
    if len(text) != 7 or not text.startswith("#"):
        return None
    try:
        int(text[1:], 16)
    except ValueError:
        return None
    return text.upper()
