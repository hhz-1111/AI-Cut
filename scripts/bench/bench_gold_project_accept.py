"""真工程验收：默认开的 gold 整段 GPU 批处理 vs CPU（真渲染 / 真编码 / 真解码）。

为什么不能只跑合成 bench：bench 是「一行特效自己拼帧 + overlay」，这里要走**真工程**：
真时间轴 `prj_eb177c7f378c`（720×1280、25fps、含一行金粉）→ 真 `render_segment`
（真 build_graph / 真 FFmpegRenderer / 真 effect_baker）→ 真 mp4 → 解码回来比。

用法（一条命令跑完，两次独立进程隔离环境变量）：
    .venv\\Scripts\\python.exe scripts\\bench\\bench_gold_project_accept.py
    # 只跑单个标签（脚本内部也用这个入口起子进程）
    .venv\\Scripts\\python.exe scripts\\bench\\bench_gold_project_accept.py run --label gpu

产物在 `workspace/reports/gold_batch_default/`：
    segment_{batch,cpu,fallback}.mp4、gold_frames_*/、compare_*.mp4、report.json、report.md
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(HERE.parent))

import golden_01031_metrics as met  # noqa: E402
from server.infra.media import find_ffmpeg  # noqa: E402

PROJECT_ID = "prj_eb177c7f378c"
#: 默认段：25fps 下 20s；金粉行在整条时间轴的 [469, 527)（行内 58 帧动画）。
START_FRAME, END_FRAME = 400, 900
GOLD_START, GOLD_END = 469, 527
OUT = ROOT / "workspace" / "reports" / "gold_batch_default"
LABELS = ("batch", "cpu", "fallback")
CANVAS = (720, 1280)


def parse_args():
    parser = argparse.ArgumentParser(description="gold 批处理真工程验收")
    parser.add_argument("action", nargs="?", default="all", choices=("all", "run", "report"))
    parser.add_argument("--label", default="batch", choices=LABELS)
    parser.add_argument("--start", type=int, default=START_FRAME)
    parser.add_argument("--end", type=int, default=END_FRAME)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.action == "run":
        run_label(args.label, args.start, args.end)
        return
    for label in LABELS:
        _spawn(label, args.start, args.end)
    write_report()


def _spawn(label: str, start: int, end: int) -> None:
    """子进程跑一个标签：环境变量在这里隔离，免得两次装配互相影响。"""
    env = dict(os.environ)
    env.pop("CUT_GPU_GOLD_BATCH", None)
    env.pop("CUT_GPU_EFFECTS", None)
    if label == "cpu":
        env["CUT_GPU_GOLD_BATCH"] = "0"
    command = [sys.executable, str(HERE), "run", "--label", label,
               "--start", str(start), "--end", str(end)]
    print(f"== {label}: {' '.join(command)}", flush=True)
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"{label} 跑失败：{done.stderr[-800:]}")
    print(done.stdout.strip().splitlines()[-1], flush=True)


def run_label(label: str, start: int, end: int) -> None:
    """一个标签的完整实测：清缓存 → 冷出片 → 单独冷烘一行 → 记录耗时。"""
    from server.api import create_app
    from server.api.routes_render import _render_kwargs
    from server.domain.render.plan_from_timeline import plan_from_timeline
    from server.domain.render.service import render_segment
    from server.domain.render.assets import collect_asset_ids
    from server.domain.timeline import Timeline
    from server.infra.project.layout import output_dir as draft_output_dir
    from server.infra.render.gpu import current as gpu_current

    if label == "fallback":
        _simulate_gpu_down()
    app = create_app()
    state = app.state
    record = state.repository.get(PROJECT_ID)
    timeline = Timeline.from_dict(record.timeline)
    baker, spec, preset = _gold_target(state, timeline)
    fps = Fraction(record.timeline["fps"])
    out = OUT / f"_{label}"
    shutil.rmtree(out, ignore_errors=True)

    result, export_sec, spent = _cold_export(state, timeline, baker, spec, preset,
                                             fps, out, start, end)
    shutil.copy2(result.output, OUT / f"segment_{label}.mp4")
    baked, bake_sec = _cold_bake(baker, spec, preset, fps, OUT / f"gold_frames_{label}")
    data = {"label": label, "start": start, "end": end,
            "export_sec": round(export_sec, 2),
            "reported_render_sec": result.elapsed_sec,
            "bake_sec": round(bake_sec, 3), "frames": result.frames,
            "render_bakes": {key: round(value, 2) for key, value in spent.items()},
            "gold_frames": baked.frame_count, "warnings": result.warnings,
            "gpu_available": gpu_current().available,
            "renderer": state.effect_baker.renderer.name,
            "cache_key": baker.key_of(spec, preset, fps)}
    (OUT / f"run_{label}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{label}: export {export_sec:.2f}s | gold bake {bake_sec:.2f}s | "
          f"gpu={data['gpu_available']} frames={result.frames}", flush=True)


def _cold_export(state, timeline, baker, spec, preset, fps, out, start, end):
    """清掉这一行的特效缓存后真出片，返回 (结果, 墙钟, 渲染内各烘焙耗时)。"""
    from server.api.routes_render import _render_kwargs
    from server.domain.render.service import render_segment

    shutil.rmtree(baker.cache_dir / baker.key_of(spec, preset, fps), ignore_errors=True)
    spent, restore = _timed_bakes()
    started = time.perf_counter()
    try:
        result = render_segment(timeline, out / "segment", start, end,
                                **_render_kwargs(state, PROJECT_ID, state.renderer))
    finally:
        restore()
    return result, time.perf_counter() - started, spent


def _cold_bake(baker, spec, preset, fps, frames_dir: Path):
    """再清一次缓存单独冷烘这一行（隔离耗时），顺便把烘焙帧拷出来当证据。"""
    shutil.rmtree(baker.cache_dir / baker.key_of(spec, preset, fps), ignore_errors=True)
    started = time.perf_counter()
    baked = baker.bake(spec, fps)
    elapsed = time.perf_counter() - started
    shutil.rmtree(frames_dir, ignore_errors=True)
    shutil.copytree(baked.frames_dir, frames_dir)
    return baked, elapsed


def _timed_bakes():
    """给 render_segment 里每一次整行烘焙计时（按 effect_id 分组），用来拆出片墙钟。

    批处理和 CPU 的差别只在烘焙；不拆开的话编码/音频/拼图的固定成本会把差异糊掉。
    """
    from server.infra.render.effect_bake import RowEffectBaker

    original = RowEffectBaker.bake
    spent: dict[str, float] = {}

    def wrapper(self, spec, fps):
        began = time.perf_counter()
        try:
            return original(self, spec, fps)
        finally:
            spent[spec.effect_id] = spent.get(spec.effect_id, 0.0) + time.perf_counter() - began

    RowEffectBaker.bake = wrapper
    return spent, lambda: setattr(RowEffectBaker, "bake", original)


def _simulate_gpu_down() -> None:
    """真实链路模拟「GPU 不可用」：批处理帧源直接返回空 → AutoEffectRenderer 回 CPU。"""
    from types import SimpleNamespace

    from server.infra.render import effect_gpu_gold

    effect_gpu_gold.gpu_current = lambda: SimpleNamespace(available=False)


def _gold_target(state, timeline):
    """从真时间轴里找出金粉那一行：拿真 spec + 真 preset + 真烘焙器。"""
    from server.domain.render.plan_from_timeline import plan_from_timeline
    from server.domain.render.assets import collect_asset_ids

    planned = plan_from_timeline(
        timeline, state.library_factory(collect_asset_ids(timeline)), state.probe,
        OUT / "_work", announce=False, fonts=state.fonts,
        style_template=state.style_template,
        animation_catalog=state.animation_catalog,
        huazi_catalog=getattr(state, "huazi_catalog", None), effects_usable=True)
    specs = [item for item in planned.plan.row_effects if item.effect_id == "gold"]
    if not specs:
        raise SystemExit("这个工程里没找到 gold 特效行")
    spec = specs[0]
    preset = state.effect_catalog.get("gold")
    return state.effect_baker, spec, preset


def write_report() -> None:
    """对比三个标签：烘焙帧（RGBA，算 alpha IoU）+ 解码成片（MAE）。"""
    runs = {label: _load_json(OUT / f"run_{label}.json") for label in LABELS}
    gold = _compare_baked(OUT / "gold_frames_batch", OUT / "gold_frames_cpu")
    video = _compare_videos(OUT / "segment_batch.mp4", OUT / "segment_cpu.mp4")
    fallback = _compare_baked(OUT / "gold_frames_fallback", OUT / "gold_frames_cpu")
    data = {"project": PROJECT_ID, "segment": [START_FRAME, END_FRAME],
            "gold_window": [GOLD_START - START_FRAME, GOLD_END - START_FRAME],
            "canvas": list(CANVAS), "runs": runs, "gold_frames_batch_vs_cpu": gold,
            "gold_frames_fallback_vs_cpu": fallback,
            "video_batch_vs_cpu": video,
            "gpu_available": runs["batch"]["gpu_available"]}
    (OUT / "report.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    _write_markdown(data)
    print(f"报告：{OUT / 'report.md'}", flush=True)


def _compare_baked(dir_a: Path, dir_b: Path) -> dict:
    """两套烘焙帧逐帧比（01031 量尺：预乘/合成到黑底 + 真 alpha IoU）。"""
    from server.infra.render.gpu_rgba import read_rgba_png

    names = sorted(path.name for path in dir_a.glob("frame_*.png"))
    records = []
    for name in names:
        left, right = read_rgba_png(dir_a / name), read_rgba_png(dir_b / name)
        records.append({"frame": int(name[6:10]), **met.compare_pair(left, right)})
    worst_mae = max(records, key=lambda row: row["mae_frame"])
    worst_iou = min(records, key=lambda row: row["alpha_iou"])
    return {"frames": len(records),
            "mae_frame": met.summarize(records, "mae_frame"),
            "mae_foreground": met.summarize(records, "mae_foreground"),
            "alpha_iou": met.summarize(records, "alpha_iou"),
            "worst_mae_frame": worst_mae["frame"],
            "worst_iou_frame": worst_iou["frame"],
            "gate_mae_ok": worst_mae["mae_frame"] <= met.TOLERANCE_MAE,
            "gate_iou_ok": met.summarize(records, "alpha_iou")["mean"]
            >= met.TOLERANCE_IOU}


def _compare_videos(path_a: Path, path_b: Path) -> dict:
    """解码两段成片逐帧比 MAE，同时落并排/闪烁/差分三个对比视频。"""
    ffmpeg = str(find_ffmpeg())
    frame_size = CANVAS[0] * CANVAS[1] * 3
    readers = [_reader(ffmpeg, path) for path in (path_a, path_b)]
    writers = _writers(ffmpeg)
    records = []
    try:
        while True:
            pair = [_read_frame(proc, frame_size) for proc in readers]
            if any(frame is None for frame in pair):
                break
            records.append(_video_frame(pair, len(records), writers))
    finally:
        for proc in readers:
            proc.stdout.close()
            proc.wait()
        for writer in writers.values():
            writer.stdin.close()
            writer.wait()
    window = [row for row in records if GOLD_START - START_FRAME <= row["frame"] < GOLD_END - START_FRAME]
    return {"frames": len(records),
            "mae_frame": met.summarize(records, "mae"),
            "mae_gold_window": met.summarize(window, "mae"),
            "worst_gold_frame": max(window, key=lambda row: row["mae"])["frame"] + START_FRAME,
            "note": "解码后成片（H.264）比，含编码噪声；alpha IoU 在烘焙帧上算"}


def _reader(ffmpeg: str, path: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path),
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _read_frame(proc: subprocess.Popen, size: int):
    raw = proc.stdout.read(size)
    if len(raw) != size:
        return None
    return np.frombuffer(raw, np.uint8).reshape(CANVAS[1], CANVAS[0], 3)


def _writers(ffmpeg: str) -> dict:
    """三个对比视频的编码进程：并排 / 闪烁（每帧交替 A/B）/ 差分（×4 放大）。"""
    sizes = {"side_by_side": CANVAS[0] * 2, "flicker": CANVAS[0], "diff": CANVAS[0]}
    return {name: subprocess.Popen(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{CANVAS[1]}",
         "-r", "25", "-i", "-", "-c:v", "libx264", "-crf", "20",
         "-pix_fmt", "yuv420p", str(OUT / f"compare_{name}.mp4")],
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        for name, width in sizes.items()}


def _video_frame(pair, index: int, writers: dict) -> dict:
    left, right = pair
    diff = np.abs(left.astype(np.int16) - right.astype(np.int16)).astype(np.uint8)
    record = {"frame": index, "mae": float(diff.mean() * 255.0 / 255.0)}
    writers["side_by_side"].stdin.write(np.concatenate([left, right], axis=1).tobytes())
    writers["flicker"].stdin.write((left if index % 2 == 0 else right).tobytes())
    writers["diff"].stdin.write(np.clip(diff * 4, 0, 255).tobytes())
    return record


def _write_markdown(data: dict) -> None:
    runs, gold, video = data["runs"], data["gold_frames_batch_vs_cpu"], data["video_batch_vs_cpu"]
    fallback = data["gold_frames_fallback_vs_cpu"]
    lines = [
        "# gold 批处理默认开：真工程验收", "",
        f"工程 `{data['project']}`，画布 720×1280 / 25fps，段 [{START_FRAME}, {END_FRAME})"
        f"（20s），金粉行 [{GOLD_START}, {GOLD_END})。", "",
        "| 项 | batch（默认开） | CPU（CUT_GPU_GOLD_BATCH=0） | 回退（GPU 模拟不可用） |",
        "| --- | ---: | ---: | ---: |",
        f"| 真出片墙钟 | {runs['batch']['export_sec']:.2f}s | {runs['cpu']['export_sec']:.2f}s "
        f"| {runs['fallback']['export_sec']:.2f}s |",
        f"| 其中烘焙（渲染内） | {_bake_text(runs['batch'])} | {_bake_text(runs['cpu'])} "
        f"| {_bake_text(runs['fallback'])} |",
        f"| 单独冷烘金粉一行 | {runs['batch']['bake_sec']:.2f}s | {runs['cpu']['bake_sec']:.2f}s "
        f"| {runs['fallback']['bake_sec']:.2f}s |",
        f"| GPU 可用 | {runs['batch']['gpu_available']} | {runs['cpu']['gpu_available']} "
        f"| {runs['fallback']['gpu_available']} |", "",
        "## 烘焙帧（RGBA）batch vs CPU", "",
        f"- 整帧 MAE 均值 {gold['mae_frame']['mean']:.4f} / 最差 {gold['mae_frame']['max']:.4f}"
        f"（第 {gold['worst_mae_frame']} 帧），门禁 ≤{met.TOLERANCE_MAE}："
        f"{'过' if gold['gate_mae_ok'] else '不过'}",
        f"- alpha IoU 均值 {gold['alpha_iou']['mean']:.4f}（最差 {gold['alpha_iou']['min']:.4f}，"
        f"第 {gold['worst_iou_frame']} 帧），门禁 ≥{met.TOLERANCE_IOU}："
        f"{'过' if gold['gate_iou_ok'] else '不过'}",
        f"- 回退（GPU 模拟不可用）vs CPU：整帧 MAE 最差 "
        f"{fallback['mae_frame']['max']:.4f}、IoU 均值 {fallback['alpha_iou']['mean']:.4f}"
        f"（{'逐字节相等' if fallback['mae_frame']['max'] == 0 else '有差异'}）", "",
        "## 解码成片 batch vs CPU", "",
        f"- 整段 {video['frames']} 帧 MAE 均值 {video['mae_frame']['mean']:.4f} / "
        f"最差 {video['mae_frame']['max']:.4f}",
        f"- 金粉窗口 MAE 均值 {video['mae_gold_window']['mean']:.4f} / "
        f"最差 {video['mae_gold_window']['max']:.4f}（第 {video['worst_gold_frame']} 帧）",
        f"- {video['note']}", "",
        "对比视频：`compare_side_by_side.mp4`、`compare_flicker.mp4`、`compare_diff.mp4`；"
        "烘焙帧在 `gold_frames_*/`。", "",
    ]
    (OUT / "report.md").write_text("\n".join(lines), encoding="utf-8")


def _bake_text(run) -> str:
    """渲染内烘焙耗时（金粉/冰雪分开写）；没记录就显示 -。"""
    spent = run.get("render_bakes") or {}
    if not spent:
        return "-"
    return "、".join(f"{name} {value:.2f}s" for name, value in spent.items())


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
