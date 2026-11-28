"""真实验收：输入侧 `-ss` 快速定位（T-02.10b）。

用 `prj_eb177c7f378c`（25fps / 57.8s / 1445 帧，含 gold/snow 特效行和空镜）量三件事：
  ① 3 个真实段：旧路径 vs 快进路径的逐帧 MAE、音视频时长、音画同步（起播/包络）；
  ② 2s/5s × 360p/720p 段渲染耗时（旧基线一起量，每格热身 + 3 次取中位）；
  ③ 整片渲染（临时工程 in_frame=630）：逐帧 MAE、时长、seek 是否真的生效。
产物：`workspace/reports/fast_seek/`（bench.json / report.md / 并排视频）。

跑法：`.venv\\Scripts\\python.exe scripts\\bench\\bench_fast_seek.py`（几分钟）。
"""

import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(HERE.parent))

from server.infra.media import find_ffmpeg, probe  # noqa: E402
from server.infra.render import fast_seek  # noqa: E402

from fast_seek_media import (audio_check, duration_diff, durations,  # noqa: E402
                            frame_mae, side_by_side)
from fast_seek_report import write_report  # noqa: E402

PROJECT_ID = "prj_eb177c7f378c"
OUT = ROOT / "workspace" / "reports" / "fast_seek"
AUDIO_RATE = 8000
#: 3 个真实段：gold 行+空镜 / snow 行+空镜 / 普通字幕+空镜
SEGMENTS = (
    {"name": "gold_空镜", "start": 469, "end": 527},
    {"name": "snow_空镜", "start": 892, "end": 1002},
    {"name": "普通字幕_空镜", "start": 1153, "end": 1216},
)
TIMING_START = 892
TIMING_LENGTHS = (("2s", 50), ("5s", 125))
CANVASES = (("720p", None), ("360p", {"w": 360, "h": 640}))
WHOLE = {"start": 630, "end": 1260}   # 临时工程：in_frame=630 的整片
EMPTY_TIMELINE = {"schema_version": "2.0", "project_id": "", "fps": "30",
                  "duration_frames": 0, "canvas": {}, "base": {}, "brolls": [],
                  "subtitles": {"enabled": False, "lines": []}, "audio_tracks": []}
#: 长源片对照：workspace/library 里的 10 分钟 720p 性能素材（只读用，不存在就跳过）。
#: 段起点 500s：旧路径要解码 15000 帧，快进只从关键帧解到 500s，收益随片长放大。
LONG_ASSET = "_perf10min/10min_720p"
LONG_START_SEC = 500
LONG_FRAMES = 150


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ctx = _context()
    data = {"project": PROJECT_ID, "segments": [], "timing": [], "whole": None,
            "long": None}
    timeline = _timeline(ctx)
    data["source"] = _source_info(ctx, timeline)
    data["timeline"] = _timeline_info(timeline)
    print("① 3 个真实段：旧 vs 快进…", flush=True)
    data["segments"] = _compare_segments(ctx, timeline)
    print("② 计时：2s/5s × 360p/720p…", flush=True)
    data["timing"] = _timing(ctx, timeline)
    print("③ 长源片对照（10 分钟素材 t=500s）…", flush=True)
    data["long"] = _long_source_timing(ctx)
    print("④ 整片渲染（临时工程 in_frame=630）…", flush=True)
    data["whole"] = _whole_film(ctx, timeline)
    data["gates"] = _gates(data)
    shutil.rmtree(OUT / "segments", ignore_errors=True)   # 中间产物太大（含字体拷件），只留结论
    (OUT / "bench.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(OUT, data)
    print(json.dumps(data["gates"], ensure_ascii=False))


def _context() -> dict:
    from server.api import create_app

    return {"state": create_app().state}


def _timeline(ctx):
    from server.domain.timeline import Timeline

    record = ctx["state"].repository.get(PROJECT_ID)
    return Timeline.from_dict(record.timeline)


def _source_info(ctx, timeline) -> dict:
    base = timeline.base or {}
    asset_id = str(base.get("asset_id") or "")
    resolver = ctx["state"].library_factory([asset_id])
    details = ctx["state"].probe.details_of(resolver.path_of(asset_id))
    return {"asset_id": asset_id, "fps": str(details.fps),
            "frames": details.frame_count,
            "size": [details.width, details.height]}


def _timeline_info(timeline) -> dict:
    data = timeline.to_dict()
    return {"fps": str(timeline.fps), "duration_frames": timeline.duration_frames,
            "canvas": data.get("canvas"),
            "base": {key: data["base"].get(key)
                     for key in ("in_frame", "out_frame", "source_fps")}}


def _set_flag(fast: bool) -> None:
    if fast:
        os.environ[fast_seek.FLAG_ENV] = "1"
    else:
        os.environ.pop(fast_seek.FLAG_ENV, None)


class RecordingRenderer:
    """包一层 state.renderer，把这次真正用的滤镜图记下来。

    为什么需要它：验收要证明"seek 真的生效了"，只看耗时会被缓存/波动骗到。
    """

    def __init__(self, inner) -> None:
        self.inner = inner
        self.graph = None

    def __call__(self, plan, graph, output):
        self.graph = graph
        return self.inner(plan, graph, output)

    def evidence(self) -> dict:
        graph = self.graph
        args = graph.command_args() if graph is not None else []
        return {"seek_sec": None if graph is None else graph.seek_sec,
                "seek_input": None if graph is None else graph.seek_input,
                "fallback_available": bool(graph is not None and graph.fallback is not None),
                "command_has_ss": "-ss" in args,
                "ss_value": args[args.index("-ss") + 1] if "-ss" in args else None}


def _render_segment(ctx, timeline, start, end, out_dir: Path, fast: bool,
                    project_id: str = PROJECT_ID):
    from server.api.routes_render import _render_kwargs
    from server.domain.render.service import render_segment

    _set_flag(fast)
    recorder = RecordingRenderer(ctx["state"].renderer)
    started = time.perf_counter()
    result = render_segment(
        timeline, out_dir, start, end,
        **_render_kwargs(ctx["state"], project_id, recorder))
    return result, time.perf_counter() - started, recorder.evidence()


def _compare_segments(ctx, timeline) -> list[dict]:
    rows = []
    fps = float(timeline.fps)
    for seg in SEGMENTS:
        folder = OUT / "segments" / seg["name"]
        # 先热身一次：首次渲染会把特效烘焙/贴图缓存补齐，那部分不该算进旧路径墙钟
        _render_segment(ctx, timeline, seg["start"], seg["end"], folder / "warm",
                        fast=False)
        old, old_wall, old_seek = _render_segment(
            ctx, timeline, seg["start"], seg["end"], folder / "old", fast=False)
        new, new_wall, new_seek = _render_segment(
            ctx, timeline, seg["start"], seg["end"], folder / "new", fast=True)
        size = (old.canvas[0], old.canvas[1])
        frames = frame_mae(old.output, new.output, size)
        audio = audio_check(old.output, new.output, fps)
        facts = {"old": durations(old.output), "new": durations(new.output)}
        compare_file = OUT / f"{seg['name']}_并排.mp4"
        side_by_side(old.output, new.output, size, compare_file)
        rows.append({
            "name": seg["name"], "start": seg["start"], "end": seg["end"],
            "frames_expected": old.frames, "canvases": list(size), "fps": fps,
            "walls": {"old": round(old_wall, 3), "new": round(new_wall, 3)},
            "elapsed": {"old": round(old.elapsed_sec, 3),
                        "new": round(new.elapsed_sec, 3)},
            "frames": frames, "audio": audio, "durations": facts,
            "duration_diff_sec": duration_diff(facts),
            "seek": {"old": old_seek, "new": new_seek},
            "compare_video": str(compare_file.relative_to(OUT)),
        })
        print(f"   {seg['name']}: 帧 MAE 最大 {frames['max_mae']:.3f}，"
              f"旧 {old.elapsed_sec:.2f}s → 新 {new.elapsed_sec:.2f}s", flush=True)
    return rows


def _timing(ctx, timeline) -> list[dict]:
    rows = []
    for canvas_name, canvas in CANVASES:
        scaled = _with_canvas(timeline, canvas)
        for label, count in TIMING_LENGTHS:
            start, end = TIMING_START, TIMING_START + count
            folder = Path(tempfile.mkdtemp(prefix="fast_seek_time_"))
            _render_segment(ctx, scaled, start, end, folder / "warm", fast=False)
            old = _timed(ctx, scaled, start, end, folder / "old", fast=False)
            new = _timed(ctx, scaled, start, end, folder / "new", fast=True)
            rows.append({
                "canvas": canvas_name, "length": label, "frames": count,
                "old": old, "new": new,
                "speedup": _speedup(old, new), "seek": new["seek"]})
            print(f"   {canvas_name}/{label}: 旧 {old['renderer_median']:.2f}s → "
                  f"新 {new['renderer_median']:.2f}s", flush=True)
            shutil.rmtree(folder, ignore_errors=True)
    return rows


def _timed(ctx, timeline, start, end, folder, fast):
    times, evidences = [], []
    for index in range(3):
        result, wall, evidence = _render_segment(
            ctx, timeline, start, end, folder / f"run{index}", fast=fast)
        times.append({"renderer_sec": result.elapsed_sec, "wall_sec": wall})
        evidences.append(evidence)
    renderer = statistics.median(item["renderer_sec"] for item in times)
    wall = statistics.median(item["wall_sec"] for item in times)
    return {"renderer_median": round(renderer, 3),
            "wall_median": round(wall, 3), "runs": times,
            "seek": evidences[-1]}


def _speedup(old, new) -> float:
    return (round(old["renderer_median"] / new["renderer_median"], 2)
            if new["renderer_median"] > 0 else 0.0)


def _with_canvas(timeline, canvas):
    if canvas is None:
        return timeline
    from server.domain.timeline import Timeline

    data = timeline.to_dict()
    data["canvas"] = {**(data.get("canvas") or {}), **canvas}
    return Timeline.from_dict(data)


def _long_source_timing(ctx) -> dict | None:
    """长源片对照：段起点 500s 的真渲染，收益应该随"前面要解码的量"放大。"""
    from server.api.routes_render import _render_kwargs  # noqa: F401（保持依赖显式）
    from server.domain.render.sources import apply_source
    from server.domain.timeline import Timeline

    state = ctx["state"]
    try:
        resolver = state.library_factory([LONG_ASSET])
        source_path = Path(resolver.path_of(LONG_ASSET))
    except (KeyError, OSError, ValueError):
        return None
    record = state.repository.create("fast_seek_long", dict(EMPTY_TIMELINE))
    folder = Path(tempfile.mkdtemp(prefix="fast_seek_long_"))
    try:
        timeline = Timeline.from_dict(record.timeline)
        apply_source(timeline, LONG_ASSET, resolver, state.probe, 0)
        data = timeline.to_dict()
        data["canvas"] = {"w": 360, "h": 640, "bg": "#000000"}
        timeline = Timeline.from_dict(data)
        start = int(round(LONG_START_SEC * float(timeline.fps)))
        end = min(start + LONG_FRAMES, timeline.duration_frames)
        _render_segment(ctx, timeline, start, end, folder / "warm", fast=False,
                        project_id=record.id)
        old = _timed(ctx, timeline, start, end, folder / "old", fast=False)
        new = _timed(ctx, timeline, start, end, folder / "new", fast=True)
        print(f"   长源片 t={LONG_START_SEC}s/360p: 旧 "
              f"{old['renderer_median']:.2f}s → 新 {new['renderer_median']:.2f}s",
              flush=True)
        breakdown = _long_breakdown(source_path, start, end - start, float(timeline.fps))
        print(f"   耗时拆解: {breakdown}", flush=True)
        return {"asset": LONG_ASSET, "source_sec": LONG_START_SEC,
                "segment_frames": end - start, "canvas": "360p",
                "old": old, "new": new, "speedup": _speedup(old, new),
                "seek": new["seek"], "breakdown": breakdown}
    finally:
        state.repository.delete(record.id)
        shutil.rmtree(folder, ignore_errors=True)


def _time_ffmpeg(args) -> float:
    started = time.perf_counter()
    done = subprocess.run(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error"] + args,
        capture_output=True)
    if done.returncode:
        raise RuntimeError(done.stderr.decode("utf-8", "replace")[-300:])
    return time.perf_counter() - started


def _long_breakdown(source: Path, start: int, count: int, fps: float) -> dict:
    """同一段：只解码/滤镜 → 加音频+响度 → 加编码，看"固定开销"占了多少。"""
    seek = f"{start / fps:.6f}"
    tail = ("scale=360:640:force_original_aspect_ratio=decrease,"
            "pad=360:640:(ow-iw)/2:(oh-ih)/2,setsar=1")
    video = f"[0:v]trim=end_frame={count},setpts=PTS-STARTPTS,{tail}[v]"
    audio = (f"[0:a]atrim=duration={count / fps:.6f},asetpts=PTS-STARTPTS,"
             f"loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    target = Path(tempfile.mkdtemp()) / "breakdown.mp4"
    rows = {
        "解码+滤镜": _time_ffmpeg(
            ["-ss", seek, "-i", str(source), "-filter_complex", video,
             "-map", "[v]", "-frames:v", str(count), "-f", "null", "-"]),
        "加音频+响度": _time_ffmpeg(
            ["-ss", seek, "-i", str(source), "-filter_complex", f"{video};{audio}",
             "-map", "[v]", "-map", "[a]", "-frames:v", str(count), "-f", "null", "-"]),
        "再加nvenc落盘": _time_ffmpeg(
            ["-ss", seek, "-i", str(source), "-filter_complex", f"{video};{audio}",
             "-map", "[v]", "-map", "[a]", "-frames:v", str(count),
             "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21",
             "-b:v", "12M", "-maxrate", "16M", "-bufsize", "24M",
             "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
             str(target)]),
    }
    shutil.rmtree(target.parent, ignore_errors=True)
    return {key: round(value, 3) for key, value in rows.items()}


def _whole_film(ctx, timeline) -> dict:
    """整片渲染也走同一条路：临时工程 base.in_frame=630，只改画布省时间。"""
    from server.api.routes_render import _render_kwargs
    from server.domain.render.service import render_project
    from server.domain.timeline.segment import crop_timeline
    from server.domain.timeline import Timeline
    from server.infra.project.layout import output_dir as draft_output_dir

    cropped = crop_timeline(timeline, WHOLE["start"], WHOLE["end"]).to_dict()
    cropped["canvas"] = {"w": 360, "h": 640, "bg": "#000000"}
    record = ctx["state"].repository.create("fast_seek_whole", cropped)
    try:
        project_id = record.id
        whole = Timeline.from_dict(record.timeline)
        base = draft_output_dir(ctx["state"].config.projects_dir, project_id)
        renders, evidences = {}, {}
        for fast in (False, True):
            _set_flag(fast)
            recorder = RecordingRenderer(ctx["state"].renderer)
            renders[fast] = render_project(
                whole, base / ("fast" if fast else "legacy"),
                **_render_kwargs(ctx["state"], project_id, recorder))
            evidences[fast] = recorder.evidence()
        size = tuple(renders[False].canvas)
        old, new = renders[False], renders[True]
        frames = frame_mae(old.output, new.output, size)
        facts = {"old": durations(old.output), "new": durations(new.output)}
        print(f"   整片：帧 MAE 最大 {frames['max_mae']:.3f}，"
              f"旧 {old.elapsed_sec:.2f}s → 新 {new.elapsed_sec:.2f}s", flush=True)
        return {"canvas": list(size), "frames": frames,
                "frames_expected": old.frames,
                "durations": facts, "duration_diff_sec": duration_diff(facts),
                "elapsed": {"old": round(old.elapsed_sec, 3),
                            "new": round(new.elapsed_sec, 3)},
                "seek": {"old": evidences[False], "new": evidences[True]},
                "in_frame": WHOLE["start"]}
    finally:
        ctx["state"].repository.delete(record.id)


def _gates(data: dict) -> dict:
    segments = data["segments"]
    worst_mae = max(row["frames"]["max_mae"] for row in segments)
    worst_duration = max(max(row["duration_diff_sec"].values()) for row in segments)
    worst_sync = max(max(row["audio"]["onset_diff_frames"],
                         abs(row["audio"]["best_lag_frames"])) for row in segments)
    fast_used = all(row["seek"]["new"]["command_has_ss"] for row in segments)
    legacy_clean = all(not row["seek"]["old"]["command_has_ss"] for row in segments)
    long_case = data.get("long") or {}
    timing_ok = bool(long_case) and long_case["new"]["renderer_median"] <= 0.4
    breakdown = long_case.get("breakdown") or {}
    video_part = breakdown.get("解码+滤镜", 99)
    whole = data.get("whole") or {}
    return {
        "段渲染快进确实生效": fast_used,
        "旧路径命令没有-ss": legacy_clean,
        "段逐帧MAE≤1/255": worst_mae <= 1.0,
        "段音视频时长差≤1帧": worst_duration <= 1 / 25 + 0.02,
        "段音画同步≤1帧": worst_sync <= 1,
        "5s360p段解码+滤镜≤0.4s（长源片）": video_part <= 0.4,
        "5s360p段总耗时≤0.4s（长源片）": timing_ok,
        "整片(帧MAE≤1/255)": (whole.get("frames") or {}).get("max_mae", 99) <= 1.0,
        "整片时长差≤1帧": max((whole.get("duration_diff_sec") or {"x": 99}).values()) <= 1 / 25 + 0.02,
        "整片快进生效": (whole.get("seek") or {}).get("new", {}).get("command_has_ss") is True,
    }


if __name__ == "__main__":
    main()
