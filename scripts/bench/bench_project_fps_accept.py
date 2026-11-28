"""真工程验收：新建 30fps 工程 vs 同源 25fps 工程（工程帧率与源片帧率解耦）。

原工程的成片是旧方案，直接逐秒比会把方案版本差算到帧率头上：先重导原工程验回归，
再用同一源片新建 25/30 两个工程走完 检测→配镜→采纳→字幕→导出，只比帧率差异。
产物：`workspace/reports/project_fps_30/`。"""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(HERE.parent))

from server.infra.media import find_ffmpeg  # noqa: E402

PROJECT_ID = "prj_eb177c7f378c"
NEW_FPS, OLD_FPS = 30, 25
OUT = ROOT / "workspace" / "reports" / "project_fps_30"
#: 同一秒抽帧对比的点：整秒对 25/30 都能精确落到源帧上。
SAMPLE_SEC = (2.0, 5.0, 10.0, 20.0, 40.0, 55.0)
AUDIO_RATE = 8000


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ctx = _context()
    print("① 原 25fps 工程整片重导（回归）…", flush=True)
    legacy = _export(ctx, PROJECT_ID)
    projects = {fps: _build_project(ctx, fps) for fps in (OLD_FPS, NEW_FPS)}
    try:
        for fps, item in projects.items():
            print(f"② 检测/配镜 {fps}fps 工程（{item['pid']}）…", flush=True)
            plan, match = _match(ctx, item["pid"])
            item["match"] = match
            item["plan"] = _plan_evidence(plan)
            item["apply"] = _apply_plan(ctx, item["pid"], plan)
            item["lines"] = _timeline_lines(ctx, item["pid"])
            print(f"③ 导出 {fps}fps 成片…", flush=True)
            item["export"] = _export(ctx, item["pid"])
        data = _compare(ctx, legacy, projects[OLD_FPS], projects[NEW_FPS])
    finally:
        for item in projects.values():
            ctx["state"].repository.delete(item["pid"])
    data["elapsed_sec"] = round(time.perf_counter() - ctx["started"], 1)
    _write_report(data)
    print(json.dumps(data["gates"], ensure_ascii=False))


def _context() -> dict:
    from server.api import create_app

    app = create_app()
    return {"app": app, "state": app.state, "started": time.perf_counter()}


def _export(ctx, project_id: str) -> dict:
    """按当前代码把工程整片导出一次；帧数/帧率/时长用探测结果。"""
    from server.api.routes_render import _render_kwargs
    from server.domain.render.service import render_project
    from server.domain.timeline import Timeline
    from server.infra.project.layout import output_dir as draft_output_dir

    state = ctx["state"]
    record = state.repository.get(project_id)
    timeline = Timeline.from_dict(record.timeline)
    output_dir = draft_output_dir(state.config.projects_dir, project_id)
    started = time.perf_counter()
    result = render_project(timeline, output_dir,
                            **_render_kwargs(state, project_id, state.renderer))
    elapsed = time.perf_counter() - started
    details = state.probe.details_of(str(result.output))
    fps = float(details.fps)
    return {"pid": project_id, "output": str(result.output),
            "frames": details.frame_count, "fps": fps,
            "duration_sec": round(details.frame_count / fps, 3),
            "elapsed_sec": round(elapsed, 2),
            "canvas": (details.width, details.height)}


def _build_project(ctx, fps: int) -> dict:
    """新建空工程（fps）→ 填同一源片（工程 fps 保持）。"""
    from server.domain.render.sources import apply_source
    from server.domain.timeline import Timeline

    state = ctx["state"]
    old = state.repository.get(PROJECT_ID)
    asset_id = str(old.timeline["base"]["asset_id"])
    empty = {"schema_version": "2.0", "project_id": "", "fps": str(fps),
             "duration_frames": 0, "canvas": {}, "base": {}, "brolls": [],
             "subtitles": {"enabled": False, "lines": []}, "audio_tracks": []}
    record = state.repository.create(f"fps验收-{fps}", empty)
    timeline = Timeline.from_dict(record.timeline)
    apply_source(timeline, asset_id, state.library_factory([asset_id]),
                 state.probe, 0)
    state.repository.save_timeline(record.id, timeline.to_dict(), record.version)
    return {"pid": record.id, "fps": str(timeline.fps),
            "source_fps": timeline.base.get("source_fps"),
            "in_frame": timeline.base["in_frame"],
            "out_frame": timeline.base["out_frame"],
            "duration_frames": timeline.duration_frames,
            "asset_id": asset_id}


def _match(ctx, project_id: str) -> tuple[dict, dict]:
    from server.api.matching_pipeline import run_match

    started = time.perf_counter()
    try:
        plan = run_match(ctx["state"], project_id, lambda *_: None)
    except Exception as exc:  # noqa: BLE001 —— 缓存没命中会要 vision key，把原因说清楚
        raise SystemExit(f"检测/配镜没跑起来（{exc}）；验收需要旧工程的检测/配镜缓存命中") from exc
    return plan, {"elapsed_sec": round(time.perf_counter() - started, 2),
                  "cached": bool(plan.get("cached"))}


def _plan_evidence(plan: dict) -> dict:
    """配镜计划的时基证据：它还是**源帧**（fps=25），不是工程帧。"""
    segments = plan.get("segments") or []
    first = segments[0] if segments else {}
    return {"fps": plan.get("fps"), "total_frames": plan.get("total_frames"),
            "segments": len(segments),
            "first_segment": [first.get("start_frame"), first.get("end_frame")]}


def _apply_plan(ctx, project_id: str, plan: dict) -> dict:
    from server.api import apply_flow

    state = ctx["state"]
    record = state.repository.get(project_id)
    return apply_flow.apply_plan_to_timeline(
        state, project_id, plan, version=record.version,
        subtitles_mode="regenerate")


def _compare(ctx, legacy: dict, old: dict, new: dict) -> dict:
    shutil.copy2(legacy["output"], OUT / "export_legacy_25.mp4")
    shutil.copy2(old["export"]["output"], OUT / "export_25.mp4")
    shutil.copy2(new["export"]["output"], OUT / "export_30.mp4")
    old_export = {**old["export"], "output": str(OUT / "export_25.mp4")}
    new_export = {**new["export"], "output": str(OUT / "export_30.mp4")}
    data = {
        "legacy": _summary(legacy),
        "old": _summary(old_export, old), "new": _summary(new_export, new),
        "same_second": _same_second_mae(old_export, new_export, old["lines"]["brolls"]),
        "audio": _audio_sync(old_export["output"], new_export["output"]),
        "brolls": _broll_relation(old["lines"], new["lines"]),
        "subtitles": _subtitle_relation(old["lines"], new["lines"]),
        "videos": _compare_videos(old_export, new_export),
    }
    data["gates"] = _gates(data)
    return data


def _timeline_lines(ctx, project_id: str) -> dict:
    """落盘后的空镜区间 / 字幕行（帧号+文本），比对两个帧率工程要用。"""
    timeline = ctx["state"].repository.get(project_id).timeline
    brolls = [{"start_frame": int(row["start_frame"]),
               "end_frame": int(row["end_frame"])}
              for row in timeline.get("brolls") or []]
    lines = [{"start_frame": int(row["start_frame"]),
              "end_frame": int(row["end_frame"]),
              "text": str(row.get("text") or "")}
             for row in (timeline.get("subtitles") or {}).get("lines") or []]
    return {"brolls": brolls, "subtitles": lines}


def _summary(export: dict, item: dict | None = None) -> dict:
    """成片数字；给 item 时把工程侧证据（源帧率/时长/计划/采纳）也带上。"""
    data = {key: export[key] for key in
            ("frames", "fps", "duration_sec", "elapsed_sec")}
    if item is not None:
        data.update({"project_fps": item["fps"],
                     "source_fps": item["source_fps"],
                     "duration_frames": item["duration_frames"],
                     "match": item["match"], "plan": item["plan"],
                     "apply": item["apply"]})
    return data


def _frames_at(path: str, fps: float, canvas) -> dict:
    """顺序解码整段，只留指定整秒的帧（rgb24 → float32）。"""
    width, height = canvas
    frame_size = width * height * 3
    targets = {int(round(sec * fps)): sec for sec in SAMPLE_SEC}
    proc = subprocess.Popen(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-i", path,
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL)
    frames, index = {}, 0
    try:
        while index <= max(targets):
            raw = proc.stdout.read(frame_size)
            if len(raw) != frame_size:
                break
            if index in targets:
                frames[targets[index]] = np.frombuffer(raw, np.uint8).reshape(
                    height, width, 3).astype(np.float32)
            index += 1
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()
    return frames


def _same_second_mae(old: dict, new: dict, old_brolls: list[dict]) -> dict:
    left = _frames_at(old["output"], old["fps"], old["canvas"])
    right = _frames_at(new["output"], new["fps"], new["canvas"])
    rows = []
    for sec in SAMPLE_SEC:
        if sec not in left or sec not in right:
            continue
        mae = round(float(np.abs(left[sec] - right[sec]).mean()), 3)
        rows.append({"sec": sec, "mae": mae,
                     "in_broll": _in_broll(sec, old_brolls, old["fps"])})
    plain = [row["mae"] for row in rows if not row["in_broll"]]
    broll = [row["mae"] for row in rows if row["in_broll"]]
    return {"points": rows,
            "plain_max": max(plain, default=None),
            "broll_max": max(broll, default=None),
            "mean": round(float(np.mean([row["mae"] for row in rows])), 3) if rows else None}


def _in_broll(sec: float, brolls: list[dict], fps: float) -> bool:
    """这一秒是否落在空镜覆盖段里（空镜素材的帧率/取帧和源片不同，允许差多一点）。"""
    frame = round(sec * fps)
    return any(row["start_frame"] <= frame < row["end_frame"] for row in brolls)


def _decode_audio(path: str) -> np.ndarray:
    done = subprocess.run(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-i", path,
         "-map", "0:a:0", "-f", "s16le", "-ac", "1", "-ar", str(AUDIO_RATE), "-"],
        capture_output=True, check=True)
    return np.frombuffer(done.stdout, np.int16).astype(np.float32) / 32768.0


def _onset_sec(samples: np.ndarray, threshold: float = 0.05) -> float:
    active = np.abs(samples) > threshold
    return float(np.argmax(active)) / AUDIO_RATE if active.any() else 0.0


def _audio_sync(old_path: str, new_path: str) -> dict:
    old, new = _decode_audio(old_path), _decode_audio(new_path)
    return {"old_onset_sec": round(_onset_sec(old), 3),
            "new_onset_sec": round(_onset_sec(new), 3),
            "onset_diff_sec": round(abs(_onset_sec(old) - _onset_sec(new)), 3),
            "old_sec": round(len(old) / AUDIO_RATE, 3),
            "new_sec": round(len(new) / AUDIO_RATE, 3)}


def _broll_relation(old: dict, new: dict) -> dict:
    """空镜区间应严格满足 ×(30/25)（同一份计划换算出来的）。"""
    ratio = NEW_FPS / OLD_FPS
    offsets = [max(abs(r["start_frame"] - round(l["start_frame"] * ratio)),
                   abs(r["end_frame"] - round(l["end_frame"] * ratio)))
               for l, r in zip(old["brolls"], new["brolls"])]
    return {"old_count": len(old["brolls"]), "new_count": len(new["brolls"]),
            "max_offset_frames": max(offsets, default=0)}


def _subtitle_relation(old: dict, new: dict) -> dict:
    """字幕行数会因"按帧判定的补缝阈值"差 ±1，所以按文本对齐比起点。"""
    starts = {}
    for row in new["subtitles"]:
        starts.setdefault(row["text"], []).append(row["start_frame"])
    offsets, matched = [], 0
    for row in old["subtitles"]:
        candidates = starts.get(row["text"])
        if not candidates:
            continue
        expected = round(row["start_frame"] * NEW_FPS / OLD_FPS)
        offsets.append(min(abs(value - expected) for value in candidates))
        matched += 1
    return {"old_count": len(old["subtitles"]), "new_count": len(new["subtitles"]),
            "matched_by_text": matched,
            "max_offset_frames": max(offsets, default=0)}


def _compare_videos(old: dict, new: dict) -> list[str]:
    """同一时刻并排/闪烁：新片每帧配老片 round(t*25) 帧（流式，不进内存）。"""
    width, height = new["canvas"]
    size = width * height * 3
    old_proc = _decoder(old["output"])
    new_proc = _decoder(new["output"])
    names = ("compare_same_second.mp4", "compare_flicker.mp4")
    writers = [_encoder(OUT / name, width * 2, height) for name in names]
    old_frame, old_index = None, 0
    new_index = 0
    try:
        while True:
            new_frame = new_proc.stdout.read(size)
            if len(new_frame) != size:
                break
            target = round(new_index * OLD_FPS / NEW_FPS)
            while old_index <= target:
                raw = old_proc.stdout.read(size)
                if len(raw) != size:
                    old_frame = None
                    break
                old_frame = np.frombuffer(raw, np.uint8).reshape(height, width, 3)
                old_index += 1
            if old_frame is None:
                break
            current = np.frombuffer(new_frame, np.uint8).reshape(height, width, 3)
            writers[0].stdin.write(np.concatenate([old_frame, current], axis=1).tobytes())
            writers[1].stdin.write((old_frame if new_index % 2 == 0 else current).tobytes())
            new_index += 1
    finally:
        for proc in (old_proc, new_proc):
            proc.stdout.close()
            proc.wait()
        for writer in writers:
            writer.stdin.close()
            writer.wait()
    return list(names)


def _decoder(path: str) -> subprocess.Popen:
    return subprocess.Popen(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-i", path,
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)


def _encoder(path: Path, width: int, height: int) -> subprocess.Popen:
    return subprocess.Popen(
        [str(find_ffmpeg()), "-y", "-hide_banner", "-loglevel", "error",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
         "-r", str(NEW_FPS), "-i", "-", "-c:v", "libx264", "-preset", "ultrafast",
         "-crf", "23", "-pix_fmt", "yuv420p", str(path)],
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _gates(data: dict) -> dict:
    old, new, same = data["old"], data["new"], data["same_second"]
    return {
        "旧工程帧数/时长不变": (data["legacy"]["frames"] == 1445
                               and abs(data["legacy"]["duration_sec"] - 57.8) <= 0.1),
        "两种帧率时长一致": abs(old["duration_sec"] - new["duration_sec"]) <= 0.1,
        "帧数换算一致": abs(new["frames"] - round(old["frames"] * NEW_FPS / OLD_FPS)) <= 1,
        "30工程帧率": abs(new["fps"] - NEW_FPS) < 0.01,
        "非空镜同秒 MAE≤2": (same["plain_max"] or 0) <= 2.0,
        "音轨起播差≤0.05s": data["audio"]["onset_diff_sec"] <= 0.05,
        "空镜帧号换算≤1": data["brolls"]["max_offset_frames"] <= 1,
        "字幕起点换算≤2": data["subtitles"]["max_offset_frames"] <= 2,
    }


def _write_report(data: dict) -> None:
    legacy, old, new = data["legacy"], data["old"], data["new"]
    same, audio, plan = data["same_second"], data["audio"], data["new"]["plan"]
    points = "；".join(f"t={row['sec']}s {row['mae']}"
                       f"{'（空镜）' if row['in_broll'] else ''}"
                       for row in same["points"])
    lines = [
        "# 新建 30fps 工程 vs 同源 25fps 工程（工程帧率与源片帧率解耦）", "",
        "源片来自 `prj_eb177c7f378c`（25fps / 57.8s / 1445 帧）。两个新工程用同一份源片、"
        "同一份配镜计划，只有工程帧率不同；原工程额外重导一次验回归。", "",
        "| 项 | 原工程 25fps | 新工程 25fps | 新工程 30fps |",
        "| --- | ---: | ---: | ---: |",
        f"| 视频帧数 | {legacy['frames']} | {old['frames']} | {new['frames']} |",
        f"| 帧率 | {legacy['fps']} | {old['fps']} | {new['fps']} |",
        f"| 容器时长 | {legacy['duration_sec']}s | {old['duration_sec']}s | "
        f"{new['duration_sec']}s |",
        f"| 出片墙钟 | {legacy['elapsed_sec']}s | {old['elapsed_sec']}s | "
        f"{new['elapsed_sec']}s |", "",
        f"同一秒抽帧 MAE：{points}；非空镜段最差 {same['plain_max']}、"
        f"空镜段最差 {same['broll_max']}（含 H.264 编码噪声，空镜按不同输出帧率取帧）。", "",
        f"音轨：起播 {audio['old_onset_sec']}s vs {audio['new_onset_sec']}s"
        f"（差 {audio['onset_diff_sec']}s），时长 {audio['old_sec']}s vs "
        f"{audio['new_sec']}s。", "",
        f"时基：配镜计划仍是源帧（fps={plan['fps']}、total={plan['total_frames']}、"
        f"{plan['segments']} 段，缓存命中 {new['match']['cached']}）；"
        f"空镜 {data['brolls']['old_count']}→{data['brolls']['new_count']} 段，"
        f"帧号偏差 ≤{data['brolls']['max_offset_frames']}；"
        f"字幕 {data['subtitles']['old_count']}→{data['subtitles']['new_count']} 行，"
        f"按文本对齐 {data['subtitles']['matched_by_text']} 行，"
        f"起点偏差 ≤{data['subtitles']['max_offset_frames']} 帧"
        "（帧号补缝阈值在 25/30 下差一档，行数可能差 ±1）。", "",
        "## 判定", "",
        *[f"- {name}：{'过' if ok else '不过'}" for name, ok in data["gates"].items()], "",
        f"总耗时 {data['elapsed_sec']}s；对比视频 `compare_same_second.mp4`"
        "（左 25fps / 右 30fps）、`compare_flicker.mp4`。", "",
    ]
    (OUT / "report.md").write_text("\n".join(lines), encoding="utf-8")
    (OUT / "report.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(f"报告：{OUT / 'report.md'}", flush=True)


if __name__ == "__main__":
    main()
