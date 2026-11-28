"""出片时准备"整行特效"：烘焙每一行 → 路径表 + 叠加条目；失败的行要回到 ASS。

为什么失败要重算施工单：这些行已经从 ASS 里摘掉了（整行由烘焙层负责），
烘焙失败还不回去的话，画面上那一行字会凭空消失。所以流程是：
  ① 先按"这台机器能烘焙"出施工单；② 烘焙；③ 失败行带 `effect_skip` 重建施工单
（重建只写 ASS、不跑 ffmpeg，成本可以忽略）。
重建后剩下的行还要再烘（它们没进过 skip），所以最多重排 2 轮；任何一轮失败的行
都并进 skip，最终保证"每个没图的行都还在 ASS 里"。

放这个文件而不是塞 `service.py`：`service.py` 已经 296 行，再加就顶到 AGENTS 红线。
"""

from .models import RowEffectFrameOverlay
from .rules import PlanWarning

PREFIX = "EFFECT"
#: 最多重排几次（每轮把新失败的行并进 skip；行数有限，2 轮足够兜住）
MAX_REPLANS = 2


def usable(baker) -> bool:
    """烘焙器能不能用（缺参数表/缺 ffmpeg/缺 opencv 都算不能）。"""
    if baker is None:
        return False
    try:
        return bool(baker.available())
    except Exception:  # noqa: BLE001 —— 探测失败等于不可用
        return False


def warn_backend_missing(warnings: list[PlanWarning], animation_catalog,
                         project=None) -> None:
    """整行特效不可用、而工程里真的用了这类预设时，才提醒（别没事吓人）。"""
    if animation_catalog is None or not hasattr(animation_catalog, "presets"):
        return
    effects = {preset.id: preset.name for preset in animation_catalog.presets
               if getattr(preset, "effect", "")}
    if not effects or project is None:
        return
    used = _used_effect_presets(project, effects)
    if not used:
        return
    warnings.append(PlanWarning(
        f"{PREFIX}_BACKEND_MISSING",
        f"整行特效不可用（缺参数表/ffmpeg/opencv）：{'、'.join(used)} 这次退回旧的近似效果"))


def _used_effect_presets(project, effects: dict[str, str]) -> list[str]:
    """时间轴里实际用到的整行特效预设名（按出现顺序去重）。"""
    raw = getattr(project, "subtitles", None) or {}
    names: list[str] = []
    for line in raw.get("lines") or []:
        preset_id = (line.get("animation") or {}).get("preset") or ""
        name = effects.get(preset_id)
        if name and name not in names:
            names.append(name)
    return names


def prepare(planned, paths: dict[str, str], baker, fps,
            warnings: list[PlanWarning]) -> set[tuple[int, str]]:
    """烘焙计划里的特效行；返回失败行的 (start_frame, text)，供重建施工单。"""
    overlays = list(planned.plan.row_effects)
    planned.plan.row_effect_frames = []
    failed: set[tuple[int, str]] = set()
    for spec in overlays:
        baked = _bake(baker, spec, fps)
        if baked is None:
            failed.add((spec.start_frame, spec.text))
            _warn(warnings, f"「{spec.text}」这一行的整行特效没烘出来，这一行退回普通字幕")
            continue
        paths[spec.id] = str(baked.video_path)
        planned.plan.row_effect_frames.append(RowEffectFrameOverlay(
            id=spec.id, start_frame=spec.start_frame, end_frame=spec.end_frame,
            left=0, top=0))
    return failed


def _bake(baker, spec, fps):
    try:
        return baker.bake(spec, fps)
    except Exception:  # noqa: BLE001 —— 烘焙失败只影响这一行，别让整片挂掉
        return None


def bake_or_replan(planned, paths: dict[str, str], baker, usable: bool,
                   animation_catalog, plan, project=None):
    """烘焙整行特效；失败的行带 `effect_skip` 重建施工单，让它们回到 ASS。"""
    if not usable:
        warn_backend_missing(planned.warnings, animation_catalog, project)
        return planned
    skipped: set[tuple[int, str]] = set()
    result = planned
    for _ in range(MAX_REPLANS + 1):
        failed = prepare(result, paths, baker, result.plan.fps, result.warnings)
        if not failed:
            break
        skipped |= failed
        rebuilt = plan(effect_skip=frozenset(skipped))
        _merge_warnings(rebuilt.warnings, result.warnings)
        result = rebuilt
    return result


def _warn(warnings: list, message: str) -> None:
    if any(getattr(item, "message", item) == message for item in warnings):
        return
    warnings.append(PlanWarning(f"{PREFIX}_BAKE_FAILED", message))


def _merge_warnings(target: list, source: list) -> None:
    """重建施工单会重新跑一遍 plan（同样的提醒会再加一次），按内容去重。"""
    known = {getattr(item, "message", str(item)) for item in target}
    for item in source:
        message = getattr(item, "message", str(item))
        if message not in known:
            target.append(item)
            known.add(message)
