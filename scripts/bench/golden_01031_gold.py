"""01031 金粉黄金帧：一条命令把参考片、我们 CPU、我们 GPU 逐帧比完。

用法：
  .venv\\Scripts\\python.exe scripts\\bench\\golden_01031_gold.py
  .venv\\Scripts\\python.exe scripts\\bench\\golden_01031_gold.py --skip-gpu

输出（默认 workspace/reports/effect_golden_01031/）：
  ref/f_000.png…   参考片全部帧（真值）
  ours/…           口径 A：我们的文字层（用户真实看到的样子）46 帧
  ours_reftext/…   口径 B：参考片文字层（隔离字体差）46 帧
  gpu/…            GPU 原型在同一批抽样帧上的结果
  metrics.json     全部数字
  contact.png      side-by-side 联系表（参考 | A | B | 差分×4）
  report.md        人读报告

这个文件只做编排：先量参考片 → 定口径 A 的文字层 → 跑 CPU/GPU → 汇总 → 落盘。
"一帧怎么渲"在 golden_01031_render.py，"表怎么写"在 golden_01031_report.py。
"""

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "apps"))

import golden_01031_metrics as met  # noqa: E402
import golden_01031_ref as refmod  # noqa: E402
import golden_01031_render as render  # noqa: E402
import golden_01031_report as report  # noqa: E402

DEFAULT_OUT = ROOT / "workspace" / "reports" / "effect_golden_01031"

#: GPU 抽样帧（0/4/8/…/45）。CPU 是基准必须 46 帧全跑；GPU 1080p 要 ~8s/帧，
#: 全跑会把一条命令拖到十几分钟。抽样口径固定写在这里，报告里同步写明。
GPU_FRAMES = (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 45)


def parse_args():
    parser = argparse.ArgumentParser(description="01031 金粉黄金帧对比")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--ref", default=refmod.DEFAULT_REF_VIDEO)
    parser.add_argument("--green", default=refmod.DEFAULT_GREEN_VIDEO)
    parser.add_argument("--skip-gpu", action="store_true")
    parser.add_argument("--gpu-frames", default="", help="逗号分隔的帧号；默认 0/4/…/45")
    parser.add_argument("--report-only", action="store_true",
                        help="不重跑数据，只按已有 metrics.json 重写 report.md")
    return parser.parse_args()


def summarize_rows(rows):
    """A/B 两套口径各指标的 均值/最大/最小。"""
    keys = ("mae_frame", "mae_rgb_direct", "mae_foreground", "iou_visible")
    return {label: {key: met.summarize([row[label] for row in rows], key)
                    for key in keys}
            for label in ("a", "b")}


def summarize_pair(rows):
    """CPU vs GPU 的三项指标。"""
    pairs = [row["cpu_vs_gpu"] for row in rows]
    return {key: met.summarize(pairs, key)
            for key in ("mae_frame", "mae_foreground", "alpha_iou")}


def alignment_summary(rows):
    offsets = [row["offset"] for row in rows]
    return {"frames": len(rows), "zero": offsets.count(0),
            "max_abs_offset": max(abs(value) for value in offsets),
            "wrong": [row for row in rows if row["offset"] != 0][:8],
            "offsets": offsets}


def text_info(engine, reference, style, text_a):
    """口径 A 的文字层参数 + 仓库各字体和参考文字的 IoU（"文字层差"单列）。"""
    canvas = reference["canvas"]
    font_size, outline, scale_x, _, x, y = style.scaled_values(canvas)
    return {
        "font": render.OUR_FONT, "text": render.TEXT,
        "canvas_font_size": font_size, "canvas_outline": round(outline, 3),
        "scale_x": scale_x / 100.0, "center": [x, y],
        "ink_height": round(style.ink_height_at(canvas), 2),
        "ink_box": list(met.ink_box(text_a[:, :, 3], 0.5)),
        "ref_ink_box": list(reference["box"]),
        "font_iou": render.font_table(engine, canvas, reference["box"],
                                      reference["text"][:, :, 3]),
        "note": ("参考片的字是剪映默认字重（探针最像 Noto Sans CJK Regular），仓库里只有 "
                 "Heavy/Bold，没有 Regular —— 这是字重缺失，不是金粉效果差；口径 B 已把它剥掉。"),
    }


def gate_flags(rows):
    """H7 验收线：整帧 MAE 按最差帧、alpha IoU 按最差帧判。"""
    pair = summarize_pair(rows)
    return {"mae_frame_max": pair["mae_frame"]["max"],
            "alpha_iou_min": pair["alpha_iou"]["min"],
            "pass_mae": pair["mae_frame"]["max"] <= met.TOLERANCE_MAE,
            "pass_iou": pair["alpha_iou"]["min"] >= met.TOLERANCE_IOU}


def sampling_info(reference, gpu, green):
    """把抽样口径写进 metrics.json —— GPU 是抽样的，别被以后的人当全量用。"""
    green_text = (f"0..{green['hold_start']}（粒子还在动）+ 其余静止帧"
                  if green else "本次没跑")
    return {
        "cpu": f"0..{reference['animation_frames'] - 1} 全跑"
               f"（{reference['animation_frames']} 帧，基准）",
        "gpu": ("抽样帧 " + "、".join(str(row["ref"]) for row in gpu)) if gpu else "本次没跑",
        "green": green_text,
        "hold": f"{reference['animation_frames']}..{reference['frame_count'] - 1} "
                "用 progress=1.0 的帧比",
        "note": "GPU 是抽样，只有抽到的帧和 CPU 比过；别把 GPU 的均值当 46 帧全量。",
    }


def collect(reference, info, cpu, hold, gpu, green, elapsed):
    data = {
        "generated_by": "scripts/bench/golden_01031_gold.py",
        "elapsed_sec": elapsed,
        "sampling": sampling_info(reference, gpu, green),
        "reference": {"video": reference["video"], "canvas": list(reference["canvas"]),
                      "fps": str(reference["fps"]),
                      "frame_count": reference["frame_count"],
                      "hold_start": reference["hold_start"],
                      "animation_frames": reference["animation_frames"],
                      "text_box": list(reference["box"])},
        "mapping": {"animation_frames": reference["animation_frames"],
                    "progress_of_ref_frame": "n / (animation_frames - 1)",
                    "hold_frames_compare_progress": 1.0},
        "text_layer": info,
        "cpu": {"frames": cpu["rows"], "summary": summarize_rows(cpu["rows"])},
        "hold": {"ref_frames": [reference["animation_frames"],
                               reference["frame_count"] - 1],
                 "records": hold, "summary": summarize_rows(hold)},
        "alignment": {"ours_vs_ref": alignment_summary(
            met.alignment(cpu["small"]["ref"], cpu["small"]["b"]))},
    }
    if gpu is not None:
        data["gpu"] = {"sampled_frames": [row["ref"] for row in gpu],
                       "frames": gpu, "summary": summarize_rows(gpu),
                       "cpu_vs_gpu": summarize_pair(gpu),
                       "gate": gate_flags(gpu)}
    if green is not None:
        data["green"] = {"hold_start": green["hold_start"],
                         "frames": green["frames"],
                         "summary": met.summarize(green["frames"], "mae_rb"),
                         "coverage": met.summarize(green["frames"], "coverage"),
                         "alignment": alignment_summary(green["alignment"])}
    return data


def run(args, out):
    started = time.time()
    reference = refmod.load_reference(Path(args.ref), out / "ref")
    indexes = (tuple(int(part) for part in args.gpu_frames.split(",") if part.strip())
               if args.gpu_frames else GPU_FRAMES)
    preset, assets, engine = render.build_pipeline()
    style, text_a = render.calibrate_style(engine, reference["canvas"], reference["box"])
    cpu = render.cook_cpu(preset, assets, text_a, reference["text"], reference, out,
                          set(indexes))
    hold = render.cook_hold(reference, out)
    gpu = None if args.skip_gpu else render.cook_gpu(
        preset, assets, text_a, reference["text"], reference, out, indexes)
    green = (render.cook_green(preset, assets, reference, args.green)
             if Path(args.green).is_file() else None)
    elapsed = round(time.time() - started, 1)
    info = text_info(engine, reference, style, text_a)
    return collect(reference, info, cpu, hold, gpu, green, elapsed), cpu["sheets"]


def main() -> None:
    args = parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.report_only:
        data = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
        report.write_report(out, data)
        report.print_summary(data, out)
        return
    data, sheets = run(args, out)
    report.write_contact(out, sheets)
    (out / "metrics.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    report.write_report(out, data)
    report.print_summary(data, out)


if __name__ == "__main__":
    main()
