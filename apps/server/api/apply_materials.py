"""校验要写回时间轴的空镜素材能不能用。

三条底线（apply-plan 和 broll-intervals 一样）：
  · 素材得在库里（不存在直接 422，不能等到渲染才炸）
  · 得跟这条片子**同一个项目**、且落在登记过的空镜分类里（不能串项目、不能拿源片当空镜）
  · 循环次数不能超限（素材太短、区间太长，渲染器会拦住）

报错都是给人看的中文，带上是第几段/哪个文件。
"""

from pathlib import Path

from fastapi import HTTPException

from ..domain.render.assets import AssetNotFound
from ..domain.timeline.timecode import parse_fps
from ..domain.video.apply_plan import merged_spans
from ..domain.video.match import loopable
from ..domain.video.project import is_material


def check_plan_materials(state, plan: dict, brolls: list[dict],
                         overrides: dict[int, str],
                         merges: list[list[int]] | None = None) -> list[str]:
    """手动换的素材必须存在、同项目、循环次数不超限。自动段只查文件在不在。"""
    warnings = repair_asset_refs(state, brolls, overrides)
    library = _library_of(state, {str(row["asset"]["asset_id"]) for row in brolls})
    segments = plan.get("segments") or []
    spans = merged_spans(plan, merges)
    project = str(plan.get("project", ""))

    project_fps = float(plan.get("fps") or 0.0)
    for index, chosen in overrides.items():
        entry = library.entry_of(chosen)
        segment = segments[index]
        start, end = spans.get(index, (int(segment["start_frame"]),
                                       int(segment["end_frame"])))
        check_asset(state, project, entry, end - start, f"第 {index + 1} 段",
                    project_fps=project_fps)
    return warnings


def check_interval_materials(state, project: str, brolls: list[dict],
                             project_fps: float = 0.0) -> list[str]:
    """每个手工区间的素材都要过校验。

    项目认不出来（老工程、没跑过配镜）时退一步：拿第一段素材的项目当基准，
    保证一组区间不会横跨两个项目。

    除项目/分类/循环上限外，`asset.src_in_frame`（素材原生帧）还要检查：
      · 不能越界（<0 或 >= 素材总帧）；
      · 非零入点时，素材剩余帧必须够这段用（v1 选段是固定长度，不靠循环硬凑）；
      · src_in=0 保持旧行为（只走现有循环上限，不新拦老工程）。
    """
    if not brolls:
        return []
    warnings = repair_asset_refs(state, brolls)
    library = _library_of(state, {str(row["asset"]["asset_id"]) for row in brolls})
    reference = project or library.entry_of(str(brolls[0]["asset"]["asset_id"])).project

    for index, row in enumerate(brolls, start=1):
        entry = library.entry_of(str(row["asset"]["asset_id"]))
        needed = int(row["end_frame"]) - int(row["start_frame"])
        _check_src_in(state, entry, row, index, project_fps)
        check_asset(state, reference, entry, needed, f"第 {index} 个空镜区间",
                    project_fps=project_fps)
    return warnings


def _check_src_in(state, entry, row: dict, index: int, project_fps: float) -> None:
    """重选素材时段的起点校验（素材原生帧）；非零入点剩余不够就 422 人话。"""
    label = f"第 {index} 个空镜区间"
    src_in = int((row.get("asset") or {}).get("src_in_frame", 0) or 0)
    details = state.probe.details_of(str(entry.path))
    total = int(details.frame_count or 0)
    if src_in < 0 or (total > 0 and src_in >= total):
        raise HTTPException(
            status_code=422,
            detail=f"{label}的素材起点是第 {src_in} 帧，超出了素材长度（共 {total} 帧）；"
                   f"请重新选一个时段")
    if src_in == 0:
        return
    needed = int(row["end_frame"]) - int(row["start_frame"])
    material_fps = _fps_of(details)
    factor = material_fps / project_fps if project_fps > 0 and material_fps > 0 else 1.0
    needed_src = int(round(needed * factor))
    available = max(0, total - src_in)
    if available < needed_src:
        raise HTTPException(
            status_code=422,
            detail=f"{label}这段从素材第 {src_in} 帧开始只剩 {available} 帧，"
                   f"不够这段要的 {needed_src} 帧；"
                   f"请换一条更长的素材，或把起点往前挪")


def repair_asset_refs(state, brolls: list[dict],
                      overrides: dict[int, str] | None = None) -> list[str]:
    """写时间轴前把失效 asset_id 拉回当前库：按文件名唯一匹配修正，多/无候选 422。

    库改分类/改名后，旧方案/旧快照里的 id 会指向不存在的路径；这里原地改 brolls，
    调用方随后照常落盘。只有唯一同名文件才自动改，宁可让用户重选也不猜。
    """
    if not brolls:
        return []
    library = state.library_factory([])
    by_name = _by_filename(library.entries())
    warnings, replaced = _repair_rows(brolls, library, by_name)
    if overrides:
        for index, old_id in list(overrides.items()):
            if old_id in replaced:
                overrides[index] = replaced[old_id]
    return warnings


def _by_filename(entries) -> dict[str, list]:
    table: dict[str, list] = {}
    for entry in entries:
        table.setdefault(Path(entry.filename).stem.casefold(), []).append(entry)
    return table


def _repair_rows(brolls: list[dict], library, by_name: dict):
    warnings: list[str] = []
    replaced: dict[str, str] = {}
    for index, row in enumerate(brolls, start=1):
        asset = row.get("asset") or {}
        old = str(asset.get("asset_id", ""))
        if not old or library.has(old):
            continue
        candidates = by_name.get(Path(old.replace("\\", "/")).stem.casefold(), [])
        if len(candidates) != 1:
            raise HTTPException(status_code=422,
                                detail=_ref_error(index, old, candidates))
        asset["asset_id"] = candidates[0].asset_id
        row["asset"] = asset
        replaced[old] = asset["asset_id"]
        warnings.append(f"第 {index} 段：素材「{old}」在库里改名了，"
                        f"已按同名文件改成「{asset['asset_id']}」")
    return warnings, replaced


def _ref_error(index: int, old: str, candidates: list) -> str:
    if not candidates:
        return f"第 {index} 段：素材库里没有「{old}」，也没有同名文件；请重新选素材"
    names = "、".join(f"{item.project}/{item.category}/{item.filename}"
                     for item in candidates)
    return (f"第 {index} 段：素材「{old}」改名后库里有 {len(candidates)} 个同名文件"
            f"（{names}），分不清是哪一个；请重新选素材")


def check_asset(state, project: str, entry, needed_frames: int, label: str,
                project_fps: float = 0.0) -> None:
    """这一条素材能不能用到这个项目、这个长度上。不行就抛 422。"""
    if entry.project != project:
        raise HTTPException(
            status_code=422,
            detail=f"{label}选的素材属于「{entry.project}」项目，"
                   f"不能用到「{project}」的片子里")
    if not is_material(entry.project, entry.category, state.config.projects):
        raise HTTPException(status_code=422,
                            detail=f"{entry.filename} 不是空镜分类里的素材")

    frames = _project_frames(state.probe.details_of(str(entry.path)), project_fps)
    if not loopable(needed_frames, frames):
        raise HTTPException(
            status_code=422,
            detail=f"{label}选了 {entry.filename}（{frames} 帧），"
                   f"这段要 {needed_frames} 帧；素材太短，循环次数超限，换一条长点的")


def _project_frames(details, project_fps: float) -> int:
    """素材帧数换到工程帧率（和 graph `_available_frames` 同口径）。

    工程帧率和素材帧率一样、或调用方不知道工程帧率（老接口）就不换 —— 旧行为不变。
    """
    frames = int(details.frame_count)
    material_fps = _fps_of(details)
    if project_fps > 0 and material_fps > 0 and abs(material_fps - project_fps) > 1e-6:
        frames = max(1, int(round(frames * project_fps / material_fps)))
    return frames


def _fps_of(details) -> float:
    """素材帧率（探测给字符串，29.97 是 "30000/1001"）；读不出来给 0。"""
    try:
        return float(parse_fps(details.fps)) if details.fps else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _library_of(state, ids: set[str]):
    """按素材 id 建库；有 id 不在库里就 422 说清缺哪些。"""
    try:
        return state.library_factory(sorted(ids)) if ids else state.library_factory([])
    except AssetNotFound as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
