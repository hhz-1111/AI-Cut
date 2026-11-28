"""1080p 全片 gold 特效出片对比：CPU vs GPU，一条命令跑完。
用法：.venv\\Scripts\\python.exe scripts\\bench\\bench_gpu_gold_1080p.py

出片链路 = 「每行特效独立烘焙成帧序列 + 一次 overlay 编码」。CPU/GPU 的差别只在
烘焙（帧源），overlay 编码两边完全一样，所以「烘焙秒/帧」就是全片特效的增量成本。
为什么要拆「固定开销 vs 随像素增长」：gold GPU 每帧要 4 次 libplacebo 进程调用
（2 层 × RGB/alpha 各一次），每次调用的进程+设备初始化约 1.13s、跟图大小几乎无关。
不拆开就会误以为是「1080p 像素多才慢」，去加 16bit 或减 pass 都是白费劲。
"""

import argparse, json, os, shutil, statistics, subprocess, sys, tempfile, time
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(HERE))

import bench_gold_sources as sources  # noqa: E402
import golden_01031_metrics as met  # noqa: E402
from server.api import create_app  # noqa: E402
from server.domain.render.effect_models import RowEffectSpec  # noqa: E402
from server.domain.subtitle.style import SubtitleStyle  # noqa: E402
from server.infra.render import gold_effect  # noqa: E402
from server.infra.render.effect_bake import RowEffectBaker  # noqa: E402
from server.infra.render.effect_cpu import CpuNumpyRenderer  # noqa: E402
from server.infra.render.gpu import current as gpu_current  # noqa: E402

FONT = "特黑体"
FPS = Fraction(30, 1)
CANVAS = (1920, 1080)
#: 字幕行中心放在画布高度的 80%（口播字幕的真实位置）。ROI 会被画布下边裁掉一截，
#: 这是产品里的真实情况，不是为了让 GPU 好看。
Y_RATIO = 0.80
#: 一条 3 分钟成片 = 5400 帧；金粉行时长上限 2s（config/text_effects.json max_sec）
FILM_SEC, ROW_SEC = 180.0, 2.0
#: 主行：真实 19 字口播长句（行宽接近整画布）；对照行：01031 黄金帧那行（剪映默认大字）
PRIMARY_TEXT, SHORT_TEXT = "坚持练习这三个位置，你的体态会慢慢变好", "默认文本"
ENCODER = ("-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p")
DEFAULT_OUT = ROOT / "workspace" / "reports" / "gpu_gold_1080p"
#: 素材库里没有原生 1080p 片，用这条真实口播片放大裁到 1920×1080 当底片
LIBRARY_CLIP = ROOT / "workspace" / "library" / "sample_v01.mp4"


def parse_args():
    parser = argparse.ArgumentParser(description="1080p 全片 gold 特效 CPU vs GPU 对比")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--canvas", default="1920x1080")
    parser.add_argument("--fps", default="30/1")
    parser.add_argument("--frames", type=int, default=90, help="每行动画帧数（烘出 frames+1 帧）")
    parser.add_argument("--runs", type=int, default=3, help="清缓存烘焙次数，取中位数")
    parser.add_argument("--text", default="", help="换掉主行文本；默认用真实长句")
    parser.add_argument("--batch", action="store_true",
                        help="「gpu」那一列换成整段批处理帧源（默认仍是逐帧路径）")
    return parser.parse_args()


def apply_args(args) -> None:
    global CANVAS, FPS
    width, height = args.canvas.lower().split("x")
    CANVAS, (num, den) = (int(width), int(height)), args.fps.split("/")
    FPS = Fraction(int(num), int(den))


def configs(args):
    """两种行：主行长句 + 黄金帧那行（覆盖「宽而矮」和「短而高」两种 ROI）。"""
    primary = args.text.strip() or PRIMARY_TEXT
    return [(primary, 90.0)] + ([(SHORT_TEXT, 154.0)] if primary != SHORT_TEXT else [])


def build_context():
    info = gpu_current()
    if not info.available:
        raise SystemExit(f"这台机器 GPU 不可用：{info.reason}")
    app = create_app()
    preset = app.state.effect_catalog.get("gold")
    missing = app.state.effect_assets.missing(preset)
    if missing:
        raise SystemExit(f"金粉序列素材没导入：{'、'.join(missing)}")
    return {"preset": preset, "assets": app.state.effect_assets,
            "catalog": app.state.effect_catalog, "layers": app.state.effect_baker.text_layers,
            "engine": app.state.effect_text, "ffmpeg": app.state.effect_baker.ffmpeg}


def calibrated_style(engine, text, ink_px):
    """按墨迹高迭代标定字号：libass 的「字号→墨迹高」由字体度量决定，写死换字体就偏。"""
    factor = CANVAS[1] / 1920.0
    size, x, y = ink_px / factor, CANVAS[0] / 2 / factor, CANVAS[1] * Y_RATIO / factor
    for _ in range(4):
        style = SubtitleStyle(font=FONT, size=size, x=x, y=y, width_scale=1.08)
        image = engine.whole_line(text, style, CANVAS)
        box = None if image is None else met.ink_box(image[:, :, 3], 0.5)
        if box is None:
            raise SystemExit(f"画不出这行字：{text}")
        size *= ink_px / (box[3] - box[1])
        x += (CANVAS[0] / 2 - (box[0] + box[2]) / 2) / factor
        y += (CANVAS[1] * Y_RATIO - (box[1] + box[3]) / 2) / factor
    style = SubtitleStyle(font=FONT, size=size, x=x, y=y, width_scale=1.08)
    return style, engine.whole_line(text, style, CANVAS)


def make_spec(text, style, ink_px, frames):
    return RowEffectSpec(
        id="gold1080p", effect_id="gold", text=text, start_frame=0,
        end_frame=frames, anim_frames=frames, canvas_w=CANVAS[0], canvas_h=CANVAS[1],
        style=style, x=CANVAS[0] // 2, y=int(CANVAS[1] * Y_RATIO), ink_height=ink_px)


def layout_of(ctx, image):
    """特效实际要吃多少像素：行框 → 加辉光 margin → 夹进画布（引擎自己也是这么夹的）。"""
    effect = gold_effect.effect_box(image)
    margin = gold_effect.glow_margin(ctx["preset"])
    roi = gold_effect.expand_box(effect, margin, *CANVAS)
    return {"ink_box": list(met.ink_box(image[:, :, 3], 0.5)), "effect_box": list(effect),
            "roi": list(roi), "roi_px": (roi[2] - roi[0]) * (roi[3] - roi[1]),
            "margin_px": margin}


def timed_bake(ctx, spec, renderer, cache_dir, runs):
    """冷缓存 N 次（每次先删目录）+ 热缓存 N 次；原始每次秒数都留着，不只给中位数。"""
    baker = RowEffectBaker(ctx["catalog"], ctx["layers"], ctx["assets"], cache_dir,
                           ffmpeg=ctx["ffmpeg"], renderer=renderer)
    cold, warm, baked = [], [], None
    for _ in range(runs):
        shutil.rmtree(cache_dir, ignore_errors=True)
        started = time.perf_counter()
        baked = baker.bake(spec, FPS)
        cold.append(time.perf_counter() - started)
        if baked is None or baked.frame_count != spec.anim_frames + 1:
            raise SystemExit(f"{renderer.name} 烘焙失败或帧数不对")
        started = time.perf_counter()
        baker.bake(spec, FPS)
        warm.append(time.perf_counter() - started)
        print(f"  {renderer.name} 冷缓存第 {len(cold)} 次：{cold[-1]:.1f}s", flush=True)
    return {"cold_sec": cold, "warm_sec": warm, "median_cold_sec": statistics.median(cold),
            "median_warm_sec": statistics.median(warm), "frames": baked.frame_count,
            "seq_mov": str(baked.video_path), "frames_dir": str(baked.frames_dir)}


def read_rgba(path):
    image = cv2.imdecode(np.frombuffer(Path(path).read_bytes(), np.uint8),
                         cv2.IMREAD_UNCHANGED)
    if image is None:
        raise SystemExit(f"读不出帧：{path}")
    return cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255.0


def quality_and_contact(cpu_dir, gpu_dir, frames, target):
    """逐帧比 CPU/GPU（复用 01031 量尺），同时落 4 行 × 3 列联系表。"""
    records, rows = [], []
    picks = [round(step * (frames - 1) / 3) for step in range(4)]
    for index in range(frames):
        name = f"frame_{index:04d}.png"
        cpu, gpu = read_rgba(Path(cpu_dir) / name), read_rgba(Path(gpu_dir) / name)
        records.append({"frame": index, **met.compare_pair(cpu, gpu)})
        if index in picks:
            ref = met.composed_rgb(cpu)
            rows.append([ref, met.composed_rgb(gpu), met.diff_panel(ref, gpu)])
    sheet = met.contact_sheet(rows, panel_w=640)
    ok, buffer = cv2.imencode(".png", cv2.cvtColor(sheet, cv2.COLOR_RGB2BGR))
    if not ok:
        raise SystemExit("联系表写不出去")
    Path(target).write_bytes(buffer.tobytes())
    return {"frames_compared": len(records), "contact_frames": picks,
            "summary": {key: met.summarize(records, key)
                        for key in ("mae_frame", "mae_foreground", "alpha_iou")},
            "worst_mae_frame": max(records, key=lambda row: row["mae_frame"]),
            "per_frame": records}


def _run_timed(command):
    started = time.perf_counter()
    done = subprocess.run(command, capture_output=True)
    if done.returncode != 0:
        raise SystemExit(f"ffmpeg 失败：{done.stderr.decode('utf-8', 'replace')[-400:]}")
    return time.perf_counter() - started


def build_base(ctx, target, frames):
    """1080p 底片：真实口播片放大裁切（素材库里没有原生 1080p 片，只有 720×1280）。"""
    command = [str(ctx["ffmpeg"]), "-y", "-hide_banner", "-loglevel", "error"]
    command += (["-i", str(LIBRARY_CLIP)] if LIBRARY_CLIP.is_file()
                else ["-f", "lavfi", "-i", f"testsrc2=s={CANVAS[0]}x{CANVAS[1]}:r=30:d=10"])
    command += ["-vf", (f"scale={CANVAS[0]}:{CANVAS[1]}:force_original_aspect_ratio=increase,"
                        f"crop={CANVAS[0]}:{CANVAS[1]},fps=30"),
                "-frames:v", str(frames), "-an", *ENCODER, str(target)]
    _run_timed(command)
    return target


def end_to_end(ctx, out, bake, frames):
    """两端各出一次片：overlay 参数完全一致，差只来自帧源；另跑一条不叠特效的编码基线。"""
    base = build_base(ctx, out / "base_1080p.mp4", frames)
    baseline = _run_timed([str(ctx["ffmpeg"]), "-y", "-hide_banner", "-loglevel", "error",
                           "-i", str(base), "-frames:v", str(frames), "-an", *ENCODER,
                           str(out / "baseline_no_effect.mp4")])
    graph = "overlay=0:0:shortest=1:format=auto,format=yuv420p"
    exports = {}
    for name in ("cpu", "gpu"):
        exports[name] = _run_timed([
            str(ctx["ffmpeg"]), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(base), "-i", bake[name]["seq_mov"], "-filter_complex", graph,
            "-frames:v", str(frames), "-an", *ENCODER, str(out / f"export_{name}.mp4")])
    return {"encoder": "libx264 crf=18 preset=veryfast pix_fmt=yuv420p",
            "frames": frames, "base_video": str(base),
            "baseline_encode_sec": baseline, "cpu_export_sec": exports["cpu"],
            "gpu_export_sec": exports["gpu"],
            "note": "两边 overlay/编码参数完全一致；差值只来自帧源，不来自编码。"}


def extrapolate(bake, frames):
    """3 分钟成片、平均 N 行特效时各要多花多少秒（每行按 2s=60 帧算）。"""
    row_frames = int(ROW_SEC * float(FPS))
    per_frame = {name: bake[name]["median_cold_sec"] / frames for name in ("cpu", "gpu")}
    table = []
    for count in (1, 3, 5, 10):
        effect_frames = count * row_frames
        row = {"effect_rows": count, "effect_frames": effect_frames}
        for name in ("cpu", "gpu"):
            row[f"{name}_sec"] = round(per_frame[name] * effect_frames, 1)
        row["gpu_minus_cpu_sec"] = round(row["gpu_sec"] - row["cpu_sec"], 1)
        table.append(row)
    return {"film_sec": FILM_SEC, "row_sec": ROW_SEC, "row_frames": row_frames,
            "sec_per_frame": per_frame, "table": table,
            "formula": ("特效耗时 = 行数 × 每行帧数 × 烘焙秒/帧（中位数，含落盘 PNG 和 "
                        "qtrle 编码）；成片 180s 只决定行数上限，不直接进这个式子。")}


def make_verdict(data):
    cpu = data["bake"]["cpu"]["median_cold_sec"]
    gpu = data["bake"]["gpu"]["median_cold_sec"]
    lp = data["libplacebo"]
    gpu_frame = data["per_frame"][data["spec"]["primary_text"]]["gpu"]["sec_per_frame"]
    go = gpu < cpu
    reason = ("GPU 更快，可以接进出片自动开关。" if go else
              "GPU 慢在架构而不是分辨率：gold 每帧 4 次 libplacebo 进程调用，固定开销和"
              "像素数几乎无关；不改成整段批处理（像 snow 的 metadata 像素方案）就不可能"
              "赢 CPU，16bit / 减 pass 都救不了。")
    return {"go": go, "gpu_slowdown_x": round(gpu / cpu, 2),
            "fixed_share": round(lp["fixed_per_frame_sec"] / gpu_frame, 3),
            "fixed_per_frame_sec": round(lp["fixed_per_frame_sec"], 3),
            "gpu_sec_per_frame": round(gpu_frame, 3), "reason": reason}


def _equivalence_lines(equivalence) -> list[str]:
    """批处理模式下追加「batch vs 逐帧」等价性：这是接开关前必须钉死的一条。"""
    if not equivalence:
        return []
    composed = equivalence["composed"]
    exact = equivalence["bitwise"]
    return ["", f"批处理 vs 逐帧 GPU 等价性（同参数，progress={equivalence['progress']}）："
                f"合成域单像素最大差 {max(item['max'] for item in composed):.2f}/255、"
                f"平均 {max(item['mean'] for item in composed):.4f}/255；"
                f"progress=1.0 逐字节相等={exact[-1]}。"]


def _report_tables(data) -> list[str]:
    """三块表（关键数字 / 画质与等价性 / 外推）；write_report 只负责拼装落盘。"""
    bake, x = data["bake"], data["extrapolation"]
    per_frame = data["per_frame"][data["spec"]["primary_text"]]
    quality, e2e = data["quality"], data["e2e"]
    cold = {name: "、".join(f"{value:.2f}s" for value in bake[name]["cold_sec"])
            for name in ("cpu", "gpu")}
    summary, worst = quality["summary"], quality["worst_mae_frame"]
    gpu_label = "整段批处理" if data.get("gpu_source") == "整段批处理" else "逐帧路径"
    return [
        "| 项 | CPU | GPU |", "| --- | ---: | ---: |",
        f"| 冷缓存烘焙每次 | {cold['cpu']} | {cold['gpu']} |",
        f"| 中位数（{bake['cpu']['frames']} 帧） | {bake['cpu']['median_cold_sec']:.2f}s "
        f"| {bake['gpu']['median_cold_sec']:.2f}s |",
        f"| 热缓存中位数 | {bake['cpu']['median_warm_sec']:.3f}s "
        f"| {bake['gpu']['median_warm_sec']:.3f}s |",
        f"| 单帧渲染（主行，{gpu_label}） | {per_frame['cpu']['sec_per_frame']:.3f}s "
        f"| {per_frame['gpu']['sec_per_frame']:.3f}s |",
        f"| 端到端 overlay+编码 | {e2e['cpu_export_sec']:.2f}s | {e2e['gpu_export_sec']:.2f}s |", "",
        f"画质（CPU vs GPU，{quality['frames_compared']} 帧）：整帧 MAE 最差 "
        f"{summary['mae_frame']['max']:.4f}（H7 线 ≤2）、alpha IoU 最差 "
        f"{summary['alpha_iou']['min']:.4f}（H7 线 ≥0.98），最差帧第 {worst['frame']} 帧；"
        "联系表 `contact.png`。",
        *_equivalence_lines(data.get("batch_equivalence")), "",
        x["formula"], "",
        "| 特效行数 | CPU 总耗时 | GPU 总耗时 | GPU 多花 |", "| ---: | ---: | ---: | ---: |",
        *[f"| {row['effect_rows']} | {row['cpu_sec']:.1f}s | {row['gpu_sec']:.1f}s "
          f"| {row['gpu_minus_cpu_sec']:+.1f}s |" for row in x["table"]], ""]


def write_report(out, data):
    """report.md 只放结论和关键表；完整分析在 docs/GPU_GOLD_1080P_BENCH.md。"""
    v, bake = data["verdict"], data["bake"]
    batch = data.get("gpu_source") == "整段批处理"
    fixed = ("批处理后固定开销只付一次（一条 ffmpeg / 一个 libplacebo 实例）。" if batch else
             f"GPU 单帧固定开销占 {v['fixed_share']:.0%}（{v['fixed_per_frame_sec']:.2f}s / "
             f"{v['gpu_sec_per_frame']:.2f}s），和分辨率无关。")
    lines = [
        f"# 1080p 全片 gold 特效：{'go' if v['go'] else 'no-go'}（自动生成）", "",
        "## 结论", "",
        f"- GPU 是 CPU 的 {v['gpu_slowdown_x']:.2f} 倍耗时（清缓存烘焙中位数 "
        f"CPU {bake['cpu']['median_cold_sec']:.2f}s / GPU {bake['gpu']['median_cold_sec']:.2f}s）。",
        f"- {fixed}", f"- {v['reason']}", "",
        "## 关键数字", "", *_report_tables(data),
        "完整分析（libplacebo 拆解、逐帧数据）：`docs/GPU_GOLD_1080P_BENCH.md`；"
        "原始数据：`metrics.json`。", "",
        "复现：`.venv\\Scripts\\python.exe scripts\\bench\\bench_gpu_gold_1080p.py`", "",
    ]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"报告：{out / 'report.md'}", flush=True)


def measure(args, out):
    """跑完全部量化：单帧 → libplacebo 拆解 → 烘焙 → 画质/联系表 → 端到端。"""
    started = time.perf_counter()
    ctx, rows = build_context(), configs(args)
    specs, layout, per_frame = {}, {}, {}
    for text, ink_px in rows:
        style, image = calibrated_style(ctx["engine"], text, ink_px)
        specs[text] = make_spec(text, style, ink_px, args.frames)
        layout[text] = layout_of(ctx, image)
        per_frame[text] = sources.per_frame_bench(ctx, specs[text], args.batch)
        print(f"单帧成本 {text}：{per_frame[text]}", flush=True)
    primary = specs[rows[0][0]]
    libplacebo = sources.libplacebo_bench(ctx, layout[primary.text]["roi"], CANVAS)
    bake = {}
    for name, renderer in (("cpu", CpuNumpyRenderer(ctx["layers"], ctx["assets"])),
                           ("gpu", sources.gpu_renderer(ctx, args.batch))):
        print(f"烘焙 {name}（{args.runs} 次清缓存）…", flush=True)
        bake[name] = timed_bake(ctx, primary, renderer, out / "cache" / name, args.runs)
    frames = bake["cpu"]["frames"]
    quality = quality_and_contact(bake["cpu"]["frames_dir"], bake["gpu"]["frames_dir"],
                                  frames, out / "contact.png")
    equivalence = (sources.batch_vs_frame(ctx, primary) if args.batch else None)
    return {"started": started, "ctx": ctx, "rows": rows, "primary": primary,
            "layout": layout, "per_frame": per_frame, "libplacebo": libplacebo,
            "batch": args.batch, "equivalence": equivalence, "bake": bake,
            "quality": quality, "e2e": end_to_end(ctx, out, bake, frames)}


def write_outputs(args, out, result):
    """汇总成 metrics.json + report.md；判定也在这里算，保证两个文件同源。"""
    bake = result["bake"]
    frames = bake["cpu"]["frames"]
    data = {
        "generated_by": "scripts/bench/bench_gpu_gold_1080p.py",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "elapsed_sec": round(time.perf_counter() - result["started"], 1),
        "env": {"ffmpeg": str(result["ctx"]["ffmpeg"]), "gpu": gpu_current().to_dict(),
                "cpu_count": os.cpu_count()},
        "spec": {"canvas": list(CANVAS), "fps": f"{FPS.numerator}/{FPS.denominator}",
                 "anim_frames": args.frames, "runs": args.runs, "font": FONT,
                 "y_ratio": Y_RATIO, "primary_text": result["primary"].text,
                 "texts": {text: ink_px for text, ink_px in result["rows"]}},
        "gpu_source": "整段批处理" if result["batch"] else "逐帧路径",
        "layout": result["layout"], "per_frame": result["per_frame"],
        "batch_equivalence": result["equivalence"],
        "libplacebo": result["libplacebo"], "bake": bake, "quality": result["quality"],
        "e2e": result["e2e"], "extrapolation": extrapolate(bake, frames),
    }
    data["verdict"] = make_verdict(data)
    (out / "metrics.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(out, data)
    print(f"总耗时 {data['elapsed_sec']}s；输出：{out}", flush=True)


def main() -> None:
    args = parse_args()
    apply_args(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_outputs(args, out, measure(args, out))


if __name__ == "__main__":
    main()
