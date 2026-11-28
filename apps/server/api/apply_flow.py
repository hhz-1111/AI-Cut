"""采纳方案 / 重建字幕 / 出片共用的一套编排。

为什么单独一层：自动出片现在合成一个后台 job（写方案 → 重建字幕 → 渲染），
它必须和原来的三个同步接口**完全同一套行为**。各写一份迟早走样，
所以两边都调这里；接口层只负责把错误翻成状态码。

依赖方向：本文件是 api 层编排，可以 import domain 和 infra（AGENTS §2.4）。
"""

from ..domain.timeline import Timeline
from ..domain.timeline.fps_convert import plan_at_fps, project_fps_of, source_fps_of
from ..domain.video.apply_plan import blocks_from_plan, brolls_from_plan
from . import apply_materials, apply_support, apply_subtitles


def apply_plan_to_timeline(state, project_id: str, plan: dict, *, version: int,
                           overrides: dict | None = None, skips=None,
                           merges=None, subtitles_mode: str = "keep") -> dict:
    """把方案写进时间轴（brolls + 字幕）。出错抛领域异常，由调用方翻状态码。"""
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    override_map = {int(key): str(value) for key, value in (overrides or {}).items()}
    skip_set = set(skips or [])
    merge_groups = [list(group) for group in (merges or [])]
    # 配镜计划是源帧（检测/OCR 对着源视频算的），写时间轴前统一换成工程帧；
    # 旧工程 fps==源 fps 时这里原样返回（逐字节不变），见 domain/timeline/fps_convert.py
    source_fps = source_fps_of(timeline)
    project_fps = project_fps_of(timeline)
    plan = plan_at_fps(plan, source_fps, project_fps)

    plan_warnings: list[str] = []
    brolls = brolls_from_plan(plan, override_map, skip_set, merge_groups,
                              warnings=plan_warnings,
                              max_broll_sec=getattr(state.config, "broll_max_sec", None))
    active = {index: value for index, value in override_map.items()
              if index not in skip_set}
    warnings = plan_warnings + apply_materials.check_plan_materials(
        state, plan, brolls, active, merge_groups)
    subtitles, subtitle_warning = apply_subtitles.subtitles_for(
        state, timeline, brolls, subtitles_mode)
    if subtitle_warning:
        warnings.append(subtitle_warning)

    data = dict(record.timeline)
    data["brolls"] = brolls
    data["subtitles"] = subtitles
    data["meta"] = {**dict(data.get("meta") or {}),
                    "broll_blocks": blocks_from_plan(plan, source_fps, project_fps,
                                                     brolls)}
    saved = apply_support.save_timeline(state, project_id, data, version)
    apply_support.record_reuse(state, timeline, brolls)
    return {"version": saved.version, "brolls": len(brolls),
            "subtitle_lines": len(subtitles.get("lines") or []),
            "warnings": warnings}


def rebuild_subtitles_to_timeline(state, project_id: str, version: int) -> dict:
    """按源片文案重建字幕并写回时间轴。SubtitleWorkError 由调用方翻 422。"""
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    subtitles, warnings = apply_subtitles.rebuild_timeline(state, timeline)
    saved = save_subtitles(state, record, subtitles, version)
    return {"version": saved.version,
            "lines": list(subtitles.get("lines") or []),
            "warnings": warnings}


def save_subtitles(state, record, subtitles: dict, version: int):
    """把 subtitles 字段整份写回时间轴（乐观锁在 apply_support 里）。"""
    data = dict(record.timeline)
    data["subtitles"] = subtitles
    return apply_support.save_timeline(state, record.id, data, version)
