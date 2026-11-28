"""EP-09 长片压测编排：10 分钟 720×1280 工程（用户 2026-11-13 定：30/60 分钟不做）。

用法（分阶段跑；state 落 workspace/reports/longfilm_10min/state.json）：
  python scripts/bench/bench_longfilm_10min.py --phases setup,local,cache
  python scripts/bench/bench_longfilm_10min.py --phases export
  python scripts/bench/bench_longfilm_10min.py --phases editor,stability,degrade
  python scripts/bench/bench_longfilm_10min.py --phases all      # 全跑 + finally 清理
  python scripts/bench/bench_longfilm_10min.py --cleanup          # 只清理并留证据

EP-09 是压测不是产品：临时工程/素材/出片在 finally 里必删，只留数字；
HEVC 不新增优化（素材 H.264 合成，只调现有代理链路）。共享件在 longfilm_harness.py。
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import longfilm_harness as h  # noqa: E402
from server.infra.render.gpu import current as _GPU  # noqa: E402

ALL_PHASES = ("setup", "local", "cache", "export", "editor", "stability", "degrade")


def parse_args():
    parser = argparse.ArgumentParser(description="EP-09 10 分钟长片压测")
    parser.add_argument("--phases", default=",".join(ALL_PHASES))
    parser.add_argument("--cleanup", action="store_true", help="删临时工程/素材/出片并留证据")
    return parser.parse_args()


def phase_setup(ctx, data):
    state = ctx["state"]
    started = time.perf_counter()
    asset_id = h.build_asset(state)
    timeline = h.attach_materials(h.timeline_of(asset_id, h.MINUTES * 60), state)
    record = state.repository.create(h.PROJECT_TITLE, timeline)
    data["setup"] = {"asset_id": asset_id, "project_id": record.id,
                     "asset": h.probe(Path(state.config.library_dir) / f"{asset_id}.mp4"),
                     "timeline": {"frames": h.FRAMES,
                                  "subtitles": len(timeline["subtitles"]["lines"]),
                                  "brolls": len(timeline["brolls"]),
                                  "effect_rows": sum(1 for line in timeline["subtitles"]["lines"]
                                                     if line.get("animation"))},
                     "sec": round(time.perf_counter() - started, 1)}
    print(f"setup：工程 {record.id}，源 {data['setup']['asset']['mb']}MB", flush=True)


def phase_local(ctx, data):
    """打开工程 / 字幕重建 / 本地切镜头 / 48s 子工程 AI 检测配镜（10 分钟靠它外推）。"""
    from server.domain.render.subtitle_overlays import overlays_of
    from server.domain.render.subtitle_track import subtitle_spec
    from server.domain.timeline import Timeline
    from server.domain.video import detect_layout

    state, pid = ctx["state"], data["setup"]["project_id"]
    started = time.perf_counter()
    timeline = Timeline.from_dict(state.repository.get(pid).timeline)
    open_sec = round(time.perf_counter() - started, 3)
    workdir = h.OUT / "work"
    workdir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    spec = subtitle_spec(timeline, workdir, h.CANVAS, timeline.fps, state.fonts,
                         state.style_template, [], catalog=state.animation_catalog,
                         huazi_catalog=state.huazi_catalog, effects_usable=True)
    subtitle_sec = round(time.perf_counter() - started, 2)
    started = time.perf_counter()
    overlays = overlays_of(timeline, h.CANVAS, state.style_template, state.animation_catalog,
                           state.huazi_catalog, effects_usable=True)
    overlay_sec = round(time.perf_counter() - started, 2)
    video = str(Path(state.config.library_dir) / f"{data['setup']['asset_id']}.mp4")
    started = time.perf_counter()
    layout = detect_layout(video, h.FRAMES, h.FPS, state.detect_shots)
    ass = workdir / spec.filename if spec is not None else None
    data["local"] = {"open_sec": open_sec, "subtitle_build_sec": subtitle_sec,
                     "ass_bytes": None if ass is None else ass.stat().st_size,
                     "effects_build_sec": overlay_sec,
                     "effect_rows": len(overlays["row_effect"]),
                     "shot_split_sec": round(time.perf_counter() - started, 2),
                     "shots": len(layout.shots), "found_shots": layout.found_shots}
    print(f"local：{json.dumps(data['local'], ensure_ascii=False)[:600]}", flush=True)


def phase_export(ctx, data):
    """10 分钟整片导出：墙钟/RSS/临时盘/回退次数/逐行烘焙耗时。"""
    from server.api.routes_render import _render_kwargs
    from server.domain.render.service import render_project
    from server.domain.timeline import Timeline
    from server.infra.project.layout import output_dir as draft_output_dir

    state, pid = ctx["state"], data["setup"]["project_id"]
    timeline = Timeline.from_dict(state.repository.get(pid).timeline)
    output_dir = draft_output_dir(state.config.projects_dir, pid)
    effect_cache = state.config.effect_cache_dir
    (bakes, batches), restore = h.instrument_export(state)
    base_rss, cache_before = h.rss_mb(), h.dir_mb(effect_cache)
    failure, result, wall, peak = None, None, 0.0, {"rss": 0.0, "disk": 0.0}
    try:
        result, wall, peak = h.sample_export(
            [output_dir], lambda: render_project(
                timeline, output_dir, **_render_kwargs(state, pid, state.renderer)))
    except Exception as exc:  # noqa: BLE001 —— 长片可能在启动 ffmpeg 时硬失败，记录后继续
        failure = str(exc)[:800]
        peak = {"rss": h.rss_mb(), "disk": 0.0}
    finally:
        restore()
    if failure is not None:
        data["export"] = {"error": failure, "wall_sec": round(wall, 1),
                          "rss_base_mb": base_rss, "rss_peak_mb": peak["rss"],
                          "effect_bakes": bakes, "gold_batch_calls": len(batches),
                          "batch_zero_frame_fallbacks": sum(1 for item in batches
                                                            if item["frames"] == 0)}
        print(f"export 失败（已记录）：{failure[:300]}", flush=True)
        return
    command = list(getattr(result, "command", []) or [])
    data["export"] = _finish_export(result, wall, peak, base_rss, cache_before,
                                    bakes, batches, effect_cache)
    print(f"export：墙钟 {wall:.1f}s，输出 {data['export']['output']}", flush=True)


def _finish_export(result, wall, peak, base_rss, cache_before, bakes, batches,
                   effect_cache):
    """成功导出后的一组数字；命令行长度用单独探针量（bench 不掺进渲染路径）。"""
    return {"wall_sec": round(wall, 1), "output": h.probe(result.output),
            "rss_base_mb": base_rss, "rss_peak_mb": peak["rss"],
            "disk_peak_mb": round(peak["disk"], 1),
            "effect_cache_delta_mb": round(h.dir_mb(effect_cache) - cache_before, 1),
            "effect_bakes": bakes, "gold_batch_calls": len(batches),
            "batch_zero_frame_fallbacks": sum(1 for item in batches
                                              if item["frames"] == 0),
            "output_path": str(result.output)}


def phase_cache(ctx, data):
    """预览代理三档 + 缓存增量 + 现有预算。"""
    from server.infra.media.preview_proxy import proxy_of

    state = ctx["state"]
    workspace = Path(state.config.library_dir).parent
    source = Path(state.config.library_dir) / f"{data['setup']['asset_id']}.mp4"
    names = ("preview_proxy", "effect", "huazi")
    before = {name: h.dir_mb(workspace / "cache" / name) for name in names}
    proxies = {}
    for profile in ("540p", "720p", "1080p"):
        started = time.perf_counter()
        path = proxy_of(workspace, source, "h264", profile=profile,
                        source_height=data["setup"]["asset"]["height"])
        proxies[profile] = {"sec": round(time.perf_counter() - started, 2), **h.probe(path)}
    after = {name: h.dir_mb(workspace / "cache" / name) for name in names}
    data["cache"] = {"proxies": proxies,
                     "delta_mb": {name: round(after[name] - before[name], 1) for name in names},
                     "after_mb": after, "budgets": _budgets()}
    print(f"cache：{json.dumps(proxies, ensure_ascii=False)[:400]}", flush=True)


def _budgets():
    try:
        from server.infra.project.cache_budget import BUDGET_CACHES, DEFAULT_POLICIES

        return {"managed": list(BUDGET_CACHES),
                "defaults_mb": {name: getattr(policy, "budget_mb", None)
                                for name, policy in DEFAULT_POLICIES.items()}}
    except Exception as exc:  # noqa: BLE001 —— 预算模块是并行任务，没合入就如实记
        return {"error": str(exc)[:200]}


def phase_editor(ctx, data):
    """headless Edge + CDP：打开/播放 60s/拖 100 次/切行 50 次/三档画质/开关 10 次。"""
    started = time.perf_counter()
    done = subprocess.run(
        [shutil.which("node") or "node", str(HERE / "longfilm_editor_check.mjs"),
         f"--project={data['setup']['project_id']}", f"--out={h.OUT}"],
        capture_output=True, text=True, timeout=2400)
    result = {"sec": round(time.perf_counter() - started, 1)}
    if done.returncode != 0:
        result["error"] = (done.stderr or done.stdout)[-1500:]
        data["editor"] = result
        print(f"editor 失败：{result['error'][:600]}", flush=True)
        return
    data["editor"] = {**result, **json.loads((h.OUT / "editor.json").read_text(encoding="utf-8"))}
    print(f"editor：{json.dumps(data['editor'], ensure_ascii=False)[:700]}", flush=True)


def phase_stability(ctx, data):
    """开关工程 10 次（本地加载）/ 清缓存重建 / 导出中断再续。"""
    from server.domain.render.subtitle_track import subtitle_spec
    from server.domain.timeline import Timeline

    state, pid = ctx["state"], data["setup"]["project_id"]
    opens = []
    for _ in range(10):
        started = time.perf_counter()
        timeline = Timeline.from_dict(state.repository.get(pid).timeline)
        subtitle_spec(timeline, h.OUT / "work", h.CANVAS, timeline.fps, state.fonts,
                      state.style_template, [], catalog=state.animation_catalog,
                      huazi_catalog=state.huazi_catalog, effects_usable=True)
        opens.append(round(time.perf_counter() - started, 3))
    data["stability"] = {"open_10_times_sec": opens, "cache_clear": _cache_rebuild(ctx, data),
                         "interrupt": _interrupt_resume(ctx, data)}
    print(f"stability：{json.dumps(data['stability'], ensure_ascii=False)[:600]}", flush=True)


def _cache_rebuild(ctx, data):
    """删导出产生的特效缓存目录，冷重建一行 gold + 一行 snow（量清缓存后的重建成本）。"""
    from server.domain.render.subtitle_overlays import overlays_of
    from server.domain.timeline import Timeline

    state = ctx["state"]
    timeline = Timeline.from_dict(state.repository.get(data["setup"]["project_id"]).timeline)
    rows = overlays_of(timeline, h.CANVAS, state.style_template, state.animation_catalog,
                       state.huazi_catalog, effects_usable=True)["row_effect"]
    removed = 0
    for row in rows:
        key = state.effect_baker.key_of(row, state.effect_catalog.get(row.effect_id),
                                        timeline.fps)
        target = Path(state.config.effect_cache_dir) / key
        if target.is_dir():
            shutil.rmtree(target)
            removed += 1
    rebuilt = []
    for effect in ("gold", "snow"):
        row = next((item for item in rows if item.effect_id == effect), None)
        if row is None:
            continue
        started = time.perf_counter()
        baked = state.effect_baker.bake(row, timeline.fps)
        rebuilt.append({"effect": effect, "frames": None if baked is None else baked.frame_count,
                        "sec": round(time.perf_counter() - started, 2)})
    return {"removed_dirs": removed, "rebuilt": rebuilt}





def _interrupt_resume(ctx, data):
    from server.api.routes_render import _render_kwargs
    from server.domain.render.service import render_project
    from server.domain.timeline import Timeline
    from server.domain.timeline.segment import crop_timeline

    state, pid = ctx["state"], data["setup"]["project_id"]
    work = h.OUT / "segment_export"
    shutil.rmtree(work, ignore_errors=True)
    child = subprocess.Popen([sys.executable, str(Path(__file__)), "--phases", "segment"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(12)
    child.kill()
    child.wait(timeout=60)
    partial = sorted(item.name for item in work.glob("*.mp4")) if work.is_dir() else []
    timeline = Timeline.from_dict(state.repository.get(pid).timeline)
    started = time.perf_counter()
    result = render_project(crop_timeline(timeline, h.SEGMENT[0], h.SEGMENT[1]), work,
                            **_render_kwargs(state, pid, state.renderer))
    return {"partial_after_kill": partial, "resume_sec": round(time.perf_counter() - started, 1),
            "resumed_output": h.probe(result.output),
            "expected_frames": h.SEGMENT[1] - h.SEGMENT[0]}


def phase_segment(ctx, data):
    from server.api.routes_render import _render_kwargs
    from server.domain.render.service import render_project
    from server.domain.timeline import Timeline
    from server.domain.timeline.segment import crop_timeline

    state = ctx["state"]
    timeline = Timeline.from_dict(state.repository.get(data["setup"]["project_id"]).timeline)
    render_project(crop_timeline(timeline, h.SEGMENT[0], h.SEGMENT[1]), h.OUT / "segment_export",
                   **_render_kwargs(state, data["setup"]["project_id"], state.renderer))


def phase_degrade(ctx, data):
    """无 GPU → gold 批处理回 CPU（逐字节）；WebGL2 不可用在 editor mjs 里测。"""
    from dataclasses import replace

    from server.domain.render.subtitle_overlays import overlays_of
    from server.domain.timeline import Timeline
    from server.infra.render import effect_gpu_gold, gpu

    state = ctx["state"]
    timeline = Timeline.from_dict(state.repository.get(data["setup"]["project_id"]).timeline)
    rows = overlays_of(timeline, h.CANVAS, state.style_template, state.animation_catalog,
                       state.huazi_catalog, effects_usable=True)["row_effect"]
    gold = next((row for row in rows if row.effect_id == "gold"), None)
    if gold is None:
        data["degrade"] = {"error": "工程里没有 gold 行"}
        return
    preset, renderer = state.effect_catalog.get("gold"), state.effect_baker.renderer
    probe_row = replace(gold, preview_progress=(0.3, 0.7))
    started = time.perf_counter()
    frames_gpu = list(renderer.frames(preset, probe_row))
    gpu_sec = round(time.perf_counter() - started, 2)
    cpu_frames = list(renderer.cpu.frames(preset, probe_row))
    original = gpu.current
    gpu.current = effect_gpu_gold.gpu_current = lambda: replace(original(), available=False)
    try:
        started = time.perf_counter()
        fallback = list(renderer.frames(preset, probe_row))
        fallback_sec = round(time.perf_counter() - started, 2)
        batch = getattr(renderer, "gpu_gold_batch", None)
        batch_frames = [] if batch is None else list(batch.frames(preset, probe_row))
    finally:
        gpu.current = effect_gpu_gold.gpu_current = original
    data["degrade"] = {
        "gold_row": gold.id, "gpu_sec": gpu_sec, "fallback_sec": fallback_sec,
        "gpu_frames": len(frames_gpu), "fallback_frames": len(fallback),
        "batch_frames_when_unavailable": len(batch_frames),
        "fallback_byte_equal_cpu": (len(fallback) == len(cpu_frames) and all(
            np.array_equal(a, b) for a, b in zip(fallback, cpu_frames)))}
    print(f"degrade：{json.dumps(data['degrade'], ensure_ascii=False)[:400]}", flush=True)


def cleanup(ctx, data):
    """删临时工程/临时库目录/出片目录，留证据（用户工程和素材库不留垃圾）。"""
    state = ctx["state"]
    pid = (data.get("setup") or {}).get("project_id")
    removed = []
    if pid:
        try:
            state.repository.delete(pid)
            removed.append(f"工程 {pid}")
        except Exception:  # noqa: BLE001
            pass
    temp_dir = Path(state.config.library_dir) / h.TEMP_LIB
    if temp_dir.is_dir():
        shutil.rmtree(temp_dir)
        removed.append(f"素材目录 {temp_dir}")
    for target in (h.OUT / "segment_export", h.OUT / "work", h.OUT / "degrade_cache"):
        if target.is_dir():
            shutil.rmtree(target)
            removed.append(f"目录 {target}")
    project_dir = Path(state.config.projects_dir) / pid if pid else None
    if project_dir and project_dir.is_dir():
        shutil.rmtree(project_dir)
        removed.append(f"工程目录 {project_dir}")
    data["cleanup"] = {"removed": removed, "temp_lib_exists": temp_dir.is_dir(),
                       "project_exists": bool(project_dir and project_dir.is_dir())}
    print(f"cleanup：{json.dumps(data['cleanup'], ensure_ascii=False)}", flush=True)


def write_report(data):
    """自动汇总只给机器可读的原始数据，人读分析写 docs/LONGFILM_10MIN.md。"""
    export = data.get("export") or {}
    lines = ["# EP-09 10 分钟长片压测（自动汇总；分析见 docs/LONGFILM_10MIN.md）", "",
             f"- 导出：墙钟 {export.get('wall_sec')}s / RSS 峰值 {export.get('rss_peak_mb')}MB / "
             f"临时盘峰值 {export.get('disk_peak_mb')}MB / 回退 "
             f"{export.get('batch_zero_frame_fallbacks')} 次",
             f"- 清理：{json.dumps(data.get('cleanup') or {}, ensure_ascii=False)}",
             "全部原始数据见同目录 metrics.json（工程/本地/缓存/编辑器/稳定性/降级）。", ""]
    (h.OUT / "report.md").write_text("\n".join(lines), encoding="utf-8")
    (h.OUT / "metrics.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                        encoding="utf-8")


def main():
    args = parse_args()
    h.OUT.mkdir(parents=True, exist_ok=True)
    data, ctx = h.load_state(), h.context()
    data["meta"] = {"python": sys.version.split()[0], "ffmpeg": ctx["ffmpeg"],
                    "canvas": list(h.CANVAS), "fps": h.FPS, "minutes": h.MINUTES,
                    "gpu": _GPU().to_dict()}
    dispatch = {"setup": phase_setup, "local": phase_local, "export": phase_export,
                "cache": phase_cache, "editor": phase_editor, "stability": phase_stability,
                "degrade": phase_degrade, "segment": phase_segment}
    phases = ALL_PHASES if args.phases == "all" else tuple(
        item.strip() for item in args.phases.split(",") if item.strip())
    try:
        for phase in phases:
            started = time.perf_counter()
            dispatch[phase](ctx, data)
            h.save_state(data)
            print(f"[{phase}] {time.perf_counter() - started:.1f}s", flush=True)
    finally:
        if args.phases == "all" or args.cleanup:
            cleanup(ctx, data)
            h.save_state(data)
        write_report(data)


if __name__ == "__main__":
    main()
