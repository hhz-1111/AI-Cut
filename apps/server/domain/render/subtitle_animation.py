"""把时间轴里的字幕动画设置，落到每一行字幕上。

时间轴存两处：`subtitles.animation`（整片）+ `lines[].animation`（单行覆盖）。
这里负责解析、校验、把时长夹进"这一行放得下"的范围，并把提醒收集起来。

做成 `(raw_line, frames) -> AnimationSpec | None` 的解析器交给
`subtitle_lines_of`，而不是按"第几行对第几行"配对 —— 字幕会被 reflow/裁剪，
按下标配对迟早错位。
"""

from ..subtitle import AnimationCatalog, AnimationSpec, fit_to_line
from .rules import PlanWarning

PREFIX = "SUBTITLE_ANIMATION"


def animation_of(subtitles: dict, catalog: AnimationCatalog | None, fps,
                 warnings: list[PlanWarning], effects_usable: bool = False,
                 effect_skip: frozenset | None = None):
    """返回一个解析器；这单不加动画时返回 None。

    预设表缺失不算错（老部署/测试里没这个文件），只提醒一次。
    `effects_usable` = 这台机器能不能烘焙整行特效。能才把预设上的 `effect`
    带给下游；不能就当成老动画（ASS 近似 + 贴图），画面不会空白。
    `effect_skip` = 烘焙失败的行（`(start_frame, text)`），这些行也退回老链路。
    """
    if catalog is None or catalog.is_empty:
        if _asked_for_animation(subtitles):
            warnings.append(PlanWarning(
                f"{PREFIX}_MISSING",
                "字幕动画的预设表没找到（config/text_animations.json），"
                "这次没加入场动画"))
        return None

    skip = effect_skip or frozenset()
    global_spec = _parse(subtitles.get("animation"), warnings, "整片字幕动画")
    seen: set[str] = set()

    def resolve(raw, frames: int):
        spec = global_spec
        if isinstance(raw, dict) and raw.get("animation") is not None:
            spec = _parse(raw.get("animation"), warnings, "这一行的字幕动画") or spec
        if spec is None or spec.is_none:
            return None
        fitted = _fitted(spec, frames, catalog, fps, warnings, seen,
                         effects_usable=effects_usable)
        if fitted is not None and fitted.effect and _skipped(raw, skip):
            from dataclasses import replace

            fitted = replace(fitted, effect="")
        return fitted

    return resolve


def _skipped(raw, skip: frozenset) -> bool:
    if not skip or not isinstance(raw, dict):
        return False
    key = (int(raw.get("start_frame", 0)), str(raw.get("text", "")))
    return key in skip


def _fitted(spec: AnimationSpec, frames: int, catalog: AnimationCatalog, fps,
            warnings: list[PlanWarning], seen: set[str],
            effects_usable: bool = False):
    """解析预设 + 夹时长；任何一步不对都退成"这行不加动画"并说清楚。"""
    from dataclasses import replace

    try:
        preset = catalog.get(spec.preset)
    except ValueError as exc:
        _warn_once(warnings, seen, str(exc))
        return None
    fitted, note = fit_to_line(spec, fps, frames, catalog.policy,
                               preset.default_sec, preset.max_sec)
    if note:
        _warn_once(warnings, seen, note)
    if fitted.is_none:
        return None
    # 整行特效：只有这台机器能烘焙时才接管文字层（否则退回老动画，字不会消失）
    effect = preset.effect if effects_usable else ""
    return replace(fitted, effect=effect)


def _parse(raw, warnings: list[PlanWarning], label: str) -> AnimationSpec | None:
    """读一段动画配置；写坏了给提醒并返回 None（= 不做动画）。"""
    if raw is None:
        return None
    try:
        return AnimationSpec.from_dict(raw)
    except ValueError as exc:
        warnings.append(PlanWarning(f"{PREFIX}_INVALID", f"{label}写错了：{exc}"))
        return None


def _asked_for_animation(subtitles: dict) -> bool:
    """时间轴里到底有没有要求加动画（用来决定"预设表没找到"要不要提醒）。"""
    if _raw_preset(subtitles.get("animation")) not in (None, "none"):
        return True
    for raw in subtitles.get("lines") or []:
        if isinstance(raw, dict) and _raw_preset(raw.get("animation")) not in (None, "none"):
            return True
    return False


def _raw_preset(raw) -> str | None:
    if not isinstance(raw, dict):
        return None
    preset = raw.get("preset")
    return None if preset is None else str(preset).strip() or "none"


def _warn_once(warnings: list[PlanWarning], seen: set[str], message: str) -> None:
    """同一条提醒只说一次（200 行字幕不能刷 200 条一样的）。"""
    if message in seen:
        return
    seen.add(message)
    warnings.append(PlanWarning(f"{PREFIX}_TRIMMED", message))
