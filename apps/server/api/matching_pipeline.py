"""配镜流水线：检测 → 读文案 → 打标 → 配镜，带进度回调和整条计划缓存。

后台任务（`infra/jobs.py`）调这里；接口只负责提交任务和查进度。
报错用 `MatchError`（消息是给人看的），任务层会把它写进 job.error。
把工程/源片翻译成配镜输入的那组活（读字幕/认项目/打标/素材画像）在
`api/match_inputs.py`，这里只做编排，别让这个文件又涨回 300 行。

2026-11-05 的两处改动（用户要求）：切完镜头就同时读字幕（检测和 OCR 两条腿并行跑）。
2026-11-26：跨片优先避开别的片子用过的素材（库不够时 retrieval 自动放宽），
解决"素材很多却总是同几条"；同一条片子内仍然不重复。
2026-11-06：计划缓存 key 只算"本片项目配置 + 本项目素材画像"，见 `match_cache_key.py`。
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from ..domain.timeline import Timeline
from ..domain.video import detect_layout, finish_detection
from ..domain.video.beats import SegmentConfig, check_source_invariants, split_units_by_lines
from ..domain.video.brolls import DetectionConfig
from ..domain.video.copy_reading import normalize_reading, read_by_rules, windows_for
from ..domain.video.matching import match_film
from ..domain.video.materials import MaterialProfile
from ..domain.video.plan import (attach_segment_meta, build_plan,
                                 units_from_detection, with_labels)
from ..domain.video.project import is_material
from ..domain.video.script import VideoScript
from ..domain.video.style import StyleProfile
from ..infra.config_defaults import prefilter_config_of
from ..infra.project import manifest as draft_manifest
from ..infra.video import VisionUnavailable, reuse
from ..infra.video import copy_reader, sentence_grouper, subcategory_labeler
from ..infra.video.analysis_metrics import AnalysisTrace
from ..infra.video.choose import PROMPT_VERSION as CHOOSER_PROMPT, MODEL, mimo_chooser
from ..infra.video.matching_cache import cached_chooser
from ..infra.video.plan_cache import layout_fingerprint
from ..infra.video.plan_cache import file_hash, load as load_plan
from ..infra.video.plan_cache import remember_last
from ..infra.video.plan_cache import save as save_plan
from .detection_cache import get_detection, key_of, put_detection, relpath_of
from .match_cache_key import plan_key as _plan_key
from .match_forced import add_warnings as _add_forced_warnings
from .match_forced import apply_required as _apply_required
from .match_forced import forced_detection as _forced_detection
from .match_inputs import (
    MatchError,
    detection_config_of as _detection_config,
    labels_of as _labels_of,
    paths_of as _paths,
    profiles_of as _profiles_of,
    project_of as _project_of,
    record_of as _record,
    script_of as _script_of,
    source_of as _source,
)
from .style_warm import start_warm


def run_match(state, project_id: str, progress, forced_project: str = "") -> dict:
    """跑完一条片子的配镜，返回分镜计划 dict（含 cached/elapsed_sec）。"""
    trace = AnalysisTrace(state, project_id)
    library = _require_materials(state)
    started = time.monotonic()
    ctx = trace.timed("读工程/源片指纹", _start)(state, project_id)
    trace.asset_id = ctx["asset_id"]
    ctx["layout"] = layout_fingerprint(library.keys())
    # 检测/读字幕本来就是按片缓存的；先拿到它们才知道这条片子属于哪个项目，
    # 计划缓存的 key 才能只算这个项目的输入（别的片子/项目不影响本片）。
    with trace.stage("检测+读字幕"):
        detection, script = _detect_and_script(state, ctx, progress, trace)
    progress(45, "认项目…")
    with trace.stage("认项目"):
        project = _project_of(state, ctx["asset_id"], script, ctx["paths"],
                              ctx["digest"], forced_project)
    ctx["profiles"] = trace.timed("素材画像", _profiles_of)(state)
    with trace.stage("算计划缓存key"):
        key = _plan_key(ctx, project, state.config, layout=ctx["layout"])
    cached = trace.timed("查计划缓存", _use_cached_plan)(state, ctx, key, project_id, progress)
    if cached is not None:
        _record_manifest(state, project_id, key, ctx)
        # 缓存命中也要预热：重新分析同一条片时，工程可能还是空时间轴（没量过样式）
        start_warm(state, project_id, cached)
        trace.finish(cached, cached=True)
        return cached
    plan = _compute(state, ctx, detection, script, project, progress, trace)
    with trace.stage("落盘/记清单"):
        # 只记"这条片子用了哪些素材"给界面显示使用次数，不据此排掉别的片子
        reuse.record(ctx["history"], ctx["asset_id"], _used_hashes(plan, ctx["profiles"]))
        reuse.save_history(ctx["paths"]["reuse"], ctx["history"])
        plan["elapsed_sec"] = round(time.monotonic() - started, 1)
        plan["cached"] = False
        save_plan(ctx["workspace"], key, plan)
        remember_last(ctx["workspace"], project_id, plan, ctx["layout"])
        _record_manifest(state, project_id, key, ctx)
    start_warm(state, project_id, plan)
    progress(100, "完成")
    trace.finish(plan)
    return plan


def _record_manifest(state, project_id: str, plan_key: str, ctx: dict) -> None:
    """把这次用的缓存对象记进工程草稿清单，删工程/GC 时按引用清理。"""
    workspace = state.config.library_dir.parent
    detection_key = str(ctx.get("detection_key", ""))
    files = [f"plan_cache/{plan_key}.json"]
    if detection_key:
        files.append(relpath_of(workspace, detection_key))
    try:
        draft_manifest.record_analysis(
            state.config.projects_dir, project_id, plan_key=plan_key,
            detection_key=detection_key, files=files,
            source_hash=str(ctx.get("digest", "")))
    except OSError:
        # 清单只是索引：写不进去不该让几分钟的分析白跑
        return


def _use_cached_plan(state, ctx: dict, key: str, project_id: str, progress) -> dict | None:
    """整条计划缓存命中就秒回；没命中返回 None。

    老计划在 `SEGMENT_VERSION`/`MATCH_RULE_VERSION` 变了以后不会再命中（key 里带着）。
    """
    cached = load_plan(ctx["workspace"], key)
    if cached is None:
        return None
    progress(100, "命中缓存")
    cached["cached"] = True
    cached["elapsed_sec"] = 0.0
    remember_last(ctx["workspace"], project_id, cached, ctx["layout"])
    return cached


def _require_materials(state):
    """素材库一条空镜都没有就别启动；返回扫好的库，调用方顺手算布局指纹。"""
    library = state.library_factory([])
    projects = state.config.projects
    if any(is_material(entry.project, entry.category, projects) for entry in library.entries()):
        return library
    raise MatchError("素材库内暂无空镜，请先上传空镜再上传口播。")


def _start(state, project_id: str) -> dict:
    """把"跑之前就能知道的东西"一次准备好：路径、源片、内容指纹。

    计划缓存 key 不在这里算：得先知道片子是哪个项目，见 `_plan_key`。
    """
    config = state.config
    workspace = config.library_dir.parent
    record = _record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    video, fps, total_frames = _source(state, timeline)
    asset_id = str(timeline.base.get("asset_id", ""))
    paths = _paths(workspace, config)
    history = reuse.load_history(paths["reuse"])
    return {"workspace": workspace, "paths": paths, "video": video, "fps": fps,
            "total_frames": total_frames, "asset_id": asset_id,
            "digest": file_hash(video), "history": history, "profiles": {}}


def _compute(state, ctx: dict, detection, script, project, progress, trace) -> dict:
    settings = SegmentConfig.from_mapping(getattr(state.config, "segment", {}))
    # 文案强制换镜：检测只看画面，会把"助教/体系卖点"这类文案点名的段判成口播保留；
    # 这一层在切 unit 之前把该换的段补进 replaceable，并给出硬指定分类。
    detection, force = _forced_detection(state, ctx, detection, script, project)
    raw_units = units_from_detection(detection, cut_frames=force.cut_frames)
    progress(50, "给原片空镜对素材库分类…")
    with trace.stage("场景打标"):
        labeled = with_labels(raw_units,
                              _labels_of(state, script, raw_units, project, ctx["paths"]))
    labeled = _apply_required(labeled, force)
    # 打标仍按原片镜头（成本不变）；切分按检测块在块内跨镜头按句子切成 1~3 句。
    # 句子分组是纯文本一次调用（可缓存），失败/没 key 自动回退到"一条上屏一句"。
    grouper = sentence_grouper.grouper_for(
        ctx["asset_id"], ctx["workspace"], key=state.config.vision_api_key)
    with trace.stage("切段（含句子分组）"):
        grouper = trace.timed("句子分组", grouper)
        units, lines_of = _split_units(labeled, script.captions, ctx["fps"], settings,
                                       detection.replaceable, grouper)
    progress(62, "读懂每段文案…")
    # 文案理解和子类提示是两次互不依赖的外部调用：并着跑，配镜前的等待少一大截
    with ThreadPoolExecutor(max_workers=2) as pool:
        reading_job = pool.submit(trace.timed("文案理解", _readings_of),
                                  state, ctx, project, units, script)
        hint_job = pool.submit(trace.timed("子类提示", _subcategory_hints),
                               state, project, units, script, ctx)
        readings = reading_job.result()
        hints = hint_job.result()
    progress(64, "逐段配镜…")
    avoid = reuse.avoid_for(ctx["asset_id"], ctx["history"])
    plan = _plan_of(state, project, detection, units, script, ctx["profiles"],
                    ctx["asset_id"], ctx["fps"], ctx["paths"],
                    progress, readings, lines_of=lines_of, style_units=labeled,
                    hints=hints, layout=ctx["layout"], avoid=avoid, trace=trace)
    _add_detection_warnings(plan, detection)
    _add_forced_warnings(plan, force)
    _add_invariant_warnings(plan, detection, units)
    return plan


def _split_units(labeled, captions, fps, settings, intervals, grouper=None):
    """按句切素材片：把检测块传进去，块内跨镜头切；grouper 只回下标、不改字。"""
    return split_units_by_lines(labeled, captions, fps, settings,
                                intervals=intervals, grouper=grouper)


def _prefilter_config(state):
    """配镜口径开关：app.json 的 match 段（缺省 soft）。

    为什么在装配层读：`match_film` 只接受一份 PrefilterConfig（domain 不读配置文件）；
    精简 state（测试脚本）没有 config.match 就回默认 soft。
    """
    return prefilter_config_of(getattr(getattr(state, "config", None), "match", None))


def _subcategory_hints(state, project, units, script, ctx) -> dict[int, str]:
    """每段"更像哪个子类"：一条片子一次文本调用（没有子分类就不调、不花钱）。"""
    rows = [{"start_frame": unit.start_frame,
             "text": script.text_between(unit.start_frame, unit.end_frame),
             "category": unit.strategy or ""} for unit in units]
    try:
        return subcategory_labeler.hints_of(
            f"{ctx['asset_id']}@{ctx['digest']}", rows, project,
            subcategory_labeler.cache_path_of(ctx["workspace"]),
            key=state.config.vision_api_key)
    except VisionUnavailable:
        # 子类判定只是排序提示，调不通不该让整条配镜失败
        return {}


def _add_invariant_warnings(plan: dict, detection, units) -> None:
    """切分结果必须完整落在原片空镜区间里（方案 I1~I3）；不满足就写进 warnings。"""
    spans = [(item.start_frame, item.end_frame)
             for item in detection.replaceable]
    problems = check_source_invariants(spans, units)
    if problems:
        plan["warnings"] = list(plan.get("warnings") or []) + problems


def _add_detection_warnings(plan: dict, detection) -> None:
    """把检测阶段的提醒追加进 warnings（计划自己可能已有，不能覆盖）。"""
    if detection.warnings:
        plan["warnings"] = list(plan.get("warnings") or []) + list(detection.warnings)


def _readings_of(state, ctx: dict, project, units, script):
    """每段文案理解：规则先判，只有规则拿不准的段才问模型（问不到仍用规则）。

    返回 (按段对齐的 reading 列表, {起始帧: reading dict})。
    """
    windows = windows_for(script, units)
    rules = [read_by_rules(window, project) for window in windows]
    needed = [reading.needs_model for reading in rules]
    key = f"{ctx['asset_id']}@{ctx['digest']}"
    rows = copy_reader.read_windows(
        state.config.vision_api_key, key, windows, project,
        copy_reader.cache_path_of(ctx["workspace"]), needed)
    readings = [normalize_reading(row, window, project) if row
                else read_by_rules(window, project)
                for window, row in zip(windows, rows)]
    return readings, {unit.start_frame: reading.to_dict()
                      for unit, reading in zip(units, readings)}


def _detect_and_script(state, ctx: dict, progress, trace):
    """检测镜头 + 读口播字幕。冷启动时切完镜头就让两条腿并行跑（各 4 路并发）。"""
    ctx["detection_key"] = key = key_of(ctx["video"], ctx["total_frames"], state.config)
    cached = get_detection(state, key, ctx["fps"], state.config)
    if cached is not None:
        trace.count("detection_cache_hit")
        progress(34, "复用刚才的检测结果")
        with trace.stage("读字幕（缓存命中）"):
            script = _read_script(state, ctx, progress)
        return cached, script

    classify = _detectors(state, trace)
    settings = _detection_config(state)
    progress(2, "检测镜头…")
    try:
        with trace.stage("本地切镜头（detect_layout）"):
            layout = detect_layout(ctx["video"], ctx["total_frames"], ctx["fps"],
                                   detect_shots=state.detect_shots)
        # 文案里别写「字幕」：前端按关键词认步骤，写了会被认成第 2 步，步骤会往回跳
        progress(20, "判镜头中，同时读原片文字…")
        with trace.stage("检测/OCR 并行（墙钟）"):
            with ThreadPoolExecutor(max_workers=2) as pool:
                detecting = pool.submit(
                    trace.timed("逐镜头分类", finish_detection), ctx["video"],
                    ctx["fps"], layout, classify, settings,
                    _shot_progress(progress), state.fine_shot_detector)
                # OCR 不报进度：两个阶段同时报会把进度条刷乱，分类那边已经够看了
                scripting = pool.submit(trace.timed("OCR 读字幕", _read_script),
                                        state, ctx, None)
                detection = detecting.result()
                script = scripting.result()
    except VisionUnavailable as exc:
        raise MatchError(str(exc)) from exc
    trace.count("shots", len(detection.shots))
    trace.count("replaceable_intervals", len(detection.replaceable))
    trace.count("captions", len(script.captions))
    with trace.stage("边界精修"):
        detection = _refine_detection(ctx["video"], ctx["fps"], detection, settings)
    put_detection(state, key, detection, ctx["fps"], state.config)
    return detection, script


def _refine_detection(video: str, fps, detection, config: DetectionConfig | None):
    """区间首尾各挪 ±N 帧对齐真正的画面切点；没交付/接口对不上就原样返回。"""
    try:
        from ..domain.video.boundaries import refine_boundaries
        from ..infra.video.boundary import GrayDiffBoundaryRefiner
    except (ImportError, AttributeError):
        return detection
    try:
        refined, warnings = refine_boundaries(video, list(detection.replaceable),
                                              fps, GrayDiffBoundaryRefiner(),
                                              config=config)
    except Exception:  # noqa: BLE001 —— 边界只是精修，失败退回检测原值
        return detection
    if len(refined) != len(detection.replaceable):
        return detection
    return replace(detection, replaceable=list(refined),
                   warnings=tuple(detection.warnings) + tuple(warnings or ()))


def _shot_progress(progress):
    """逐镜头判类：进度接在「检测镜头」的 20% 后面往上走，别掉回个位数。"""
    def report(done: int, total: int) -> None:
        progress(20 + int(15 * done / max(total, 1)), f"判镜头 {done}/{total}")
    return report


def _read_script(state, ctx: dict, progress=None):
    if progress is not None:
        progress(38, "读口播字幕…")
    return _script_of(state, ctx["asset_id"], ctx["video"], 0,
                      ctx["total_frames"], ctx["paths"], ctx["digest"])


def _detectors(state, trace=None):
    if state.shot_classifier is None:
        raise MatchError("没有配多模态模型的 key，检测跑不了。请设环境变量 MIMO_API_KEY")
    if trace is None:
        return state.shot_classifier
    return trace.counted("classify_calls", state.shot_classifier)


def _plan_of(state, project, detection, units, script: VideoScript,
             profiles: dict[str, MaterialProfile], asset_id: str, fps,
             paths: dict, progress, readings, lines_of: dict[int, int] | None = None,
             style_units=None, hints: dict[int, str] | None = None,
             layout: str = "", avoid: set[str] | None = None,
             trace=None) -> dict:
    reading_list, reading_by_start = readings
    pairs = json.loads(paths["pairs"].read_text(encoding="utf-8")) \
        if paths["pairs"].is_file() else []
    # 风格卡用切分**之前**的镜头单元：那是"这个剪辑人怎么配空镜"，不该被句级切分带偏
    style = StyleProfile.from_units(
        asset_id, style_units or units, project=project.id,
        teacher=project.teacher_names[0] if project.teacher_names else "", fps=float(fps))
    chooser = cached_chooser(
        mimo_chooser(state.config.vision_api_key, pairs=pairs),
        paths["picks"], model=MODEL, prompt_version=CHOOSER_PROMPT,
        layout=layout)
    total = len(units)
    # 不跨片去重改成"优先避开别的片子用过的素材"：库不够时 retrieval 会放宽，
    # 不会把某一段配死。2026-11-26 用户反馈素材很多却总用同几条。
    trace.count("units", total)
    with trace.stage("配镜问模型（match_film）"):
        film = match_film(
            asset_id, units, script, list(profiles.values()), chooser, project, style,
            config=_prefilter_config(state),
            avoid=avoid,
            readings=reading_list, hints=hints or {},
            on_unit=lambda done, _total: progress(
                64 + int(30 * done / max(total, 1)), f"配镜 {done}/{total}"),
            fps=float(fps), seed_key=project.id)
    stats = getattr(chooser, "stats", {}) or {}
    trace.count("chooser_hits", stats.get("hits", 0))
    trace.count("chooser_misses", stats.get("misses", 0))
    with trace.stage("build_plan"):
        plan = build_plan(film, project, detection, units, profiles, fps=float(fps),
                          readings=reading_by_start)
        return attach_segment_meta(plan.to_dict(), detection, script.captions,
                                   lines_of, float(fps), hints=hints or {})


def _used_hashes(plan: dict, profiles: dict[str, MaterialProfile]) -> set[str]:
    hashes: set[str] = set()
    for segment in plan.get("segments") or []:
        for piece in segment.get("pieces") or []:
            profile = profiles.get(piece.get("asset_id", ""))
            if profile is not None:
                hashes.add(profile.content_hash or profile.asset_id)
    return hashes

