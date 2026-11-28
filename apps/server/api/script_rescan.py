"""项目级"补扫字幕"入口（显式触发，默认不参与任何分析）。

为什么放在 api 层：它要读工程/源片/检测缓存、写回脚本缓存和时间轴 —— 都是装配活，
domain 不碰文件（AGENTS §2.4）。补扫本身的采样/合并逻辑在
`infra/video/dense_script.py`，这里只把它接到一条具体的片子上。

用法（后端函数或 scripts/rescan_ocr.py）：
    rescan_project_scripts(state, project_id, rebuild_subtitles=True)
默认不写盘（write=False），只看它会修/补哪些字、会花多少请求。
"""

from pathlib import Path

from ..domain.timeline import Timeline
from ..domain.timeline.fps_convert import source_fps_of
from ..domain.timeline.timecode import parse_fps
from ..domain.video.script import VideoScript
from ..infra.video import script_reader, vision
from . import apply_support, detection_cache


def rescan_project_scripts(state, project_id: str, *, ranges=None,
                           step_frames: int | None = None,
                           max_requests: int | None = None,
                           reader=None, write: bool = False,
                           rebuild_subtitles: bool = False,
                           suspect_only: bool = False) -> dict:
    """对一条工程做 OCR 密集补扫：只修/补旧文案，不整段重写。

    ranges 必须是**源片帧**（跟 script 缓存同一套帧号）；不传就取检测缓存里的
    replaceable（= 空镜覆盖范围）。suspect_only=True 时只扫"旧文案完全没盖住的
    缺口"（便宜的钩子；错字/时间错位只能靠整段扫）。
    write=True 才写回 workspace/video_scripts.json；rebuild_subtitles=True 再用新
    文案重建该工程字幕。
    """
    ctx = _rescan_context(state, project_id, ranges, suspect_only)
    api_key = vision.current_api_key() or getattr(state.config, "vision_api_key", "")
    dense = script_reader.dense_rescan(
        ctx["video"], ctx["ranges"], step_frames=step_frames,
        max_requests=max_requests, reader=reader, key=api_key)
    merged = script_reader.merge_dense_captions(ctx["existing"].captions, dense.captions)
    summary = _summary_of(ctx, dense, merged)
    if write:
        _write_back(state, ctx, merged, summary, rebuild_subtitles)
    return summary


def _rescan_context(state, project_id: str, ranges, suspect_only: bool) -> dict:
    """把这条片子补扫要用的东西一次备齐：源片、帧率、脚本缓存、扫描范围。"""
    record = _record_of(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    asset_id = str((timeline.base or {}).get("asset_id", ""))
    if not asset_id:
        raise RuntimeError("这个工程还没指定源片，补扫不了字幕")
    video = str(state.library_factory([asset_id]).path_of(asset_id))
    details = state.probe.details_of(video)
    cache_path = Path(state.config.workspace_dir) / script_reader.CACHE_NAME
    scripts = script_reader.load_scripts(cache_path)
    key = _script_key(scripts, asset_id, apply_support.source_digest(state, asset_id))
    existing = scripts.get(key) or VideoScript(asset_id=asset_id, captions=())

    spans = list(ranges) if ranges else _broll_ranges(
        state, video, int(details.frame_count), float(parse_fps(details.fps)))
    if suspect_only:
        spans = script_reader.suspect_ranges(existing.captions, spans) if spans else []
    if not spans:
        raise RuntimeError(
            "没找到要补扫的帧范围：要么这条片子没有空镜覆盖区间（先正常分析一次），"
            "要么 --suspect-only 没发现缺口；显式传 ranges=源片帧区间也可以")
    return {"record": record, "timeline": timeline, "asset_id": asset_id,
            "video": video, "cache_path": cache_path, "scripts": scripts,
            "key": key, "existing": existing, "ranges": spans,
            "source_fps": float(source_fps_of(timeline))}


def _summary_of(ctx: dict, dense, merged) -> dict:
    return {
        "project_id": str(ctx["record"].id),
        "asset_id": ctx["asset_id"],
        "ranges": [(int(a), int(b)) for a, b in ctx["ranges"]],
        "video": ctx["video"],
        "source_fps": ctx["source_fps"],
        "script_key": ctx["key"],
        "frames": len(dense.frames),
        "requests": dense.requests,
        "truncated": dense.truncated,
        "existing_captions": len(ctx["existing"].captions),
        "dense_captions": len(dense.captions),
        "repaired": [_caption_dict(item) for item in merged.repaired],
        "added": [_caption_dict(item) for item in merged.added],
        "captions_after": len(merged.captions),
        "written": False,
        "subtitle_lines": [],
        "warnings": [],
    }


def _write_back(state, ctx: dict, merged, summary: dict,
                rebuild_subtitles: bool) -> None:
    """写脚本缓存；需要时用新文案重建工程字幕。"""
    ctx["scripts"][ctx["key"]] = VideoScript(
        asset_id=ctx["asset_id"], captions=tuple(merged.captions))
    script_reader.save_scripts(ctx["cache_path"], ctx["scripts"])
    summary["written"] = True
    if rebuild_subtitles:
        summary.update(_rebuild_subtitles(state, ctx["record"], ctx["timeline"]))


def _record_of(state, project_id: str):
    try:
        return state.repository.get(project_id)
    except Exception as exc:  # noqa: BLE001 —— ProjectNotFound 是领域异常，这里翻成人话
        raise RuntimeError(f"没有这个工程：{project_id}（{exc}）") from exc


def _broll_ranges(state, video: str, total_frames: int,
                  fps: float) -> list[tuple[int, int]]:
    """空镜覆盖范围 = 检测缓存里的 replaceable（源片帧），不是整条片子。"""
    config = state.config
    key = detection_cache.key_of(video, total_frames, config)
    detection = detection_cache.get_detection(state, key, fps, config)
    if detection is None:
        return []
    return [(item.start_frame, item.end_frame) for item in detection.replaceable]


def _script_key(scripts: dict, asset_id: str, digest: str) -> str:
    """这条片子的脚本缓存 key：优先 asset_id@内容哈希，老缓存可能只有 asset_id。"""
    candidates = [f"{asset_id}@{digest}", asset_id] if digest else [asset_id]
    for key in candidates:
        if key in scripts:
            return key
    return candidates[0]


def _rebuild_subtitles(state, record, timeline) -> dict:
    """用新文案重建工程字幕；失败只警告，不让补扫结果白写。"""
    from . import apply_subtitles

    try:
        subtitles, warnings = apply_subtitles.rebuild_timeline(state, timeline)
    except Exception as exc:  # noqa: BLE001 —— 字幕重建失败不该把脚本缓存也回滚
        return {"warnings": [f"字幕重建失败：{exc}"]}
    data = dict(record.timeline)
    data["subtitles"] = subtitles
    saved = apply_support.save_timeline(state, record.id, data, record.version)
    lines = list(subtitles.get("lines") or [])
    return {"written": True, "version": saved.version,
            "subtitle_lines": [{"start": item.get("start_frame"),
                                "end": item.get("end_frame"),
                                "text": item.get("text")} for item in lines],
            "warnings": list(warnings)}


def _caption_dict(caption) -> dict:
    return {"start_frame": int(caption.start_frame),
            "end_frame": int(caption.end_frame),
            "text": str(caption.text or "")}
