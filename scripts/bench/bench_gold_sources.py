"""gold bench 的帧源与逐次调用计时：入口脚本只负责编排。

从 `bench_gpu_gold_1080p.py` 抽出来，是因为入口已经 400 行（AGENTS.md 硬上限）；
这里只做「选帧源 / 拆 libplacebo 单次调用 / 批处理 vs 逐帧等价性」，不写报告。
"""

import statistics
import tempfile
import time
from pathlib import Path

import numpy as np

from server.infra.render import gpu_gold, gpu_rgba, gpu_shader
from server.infra.render.effect_cpu import CpuNumpyRenderer
from server.infra.render.effect_gpu_gold import GpuGoldBatchRenderer

#: 等价性对比只看这 3 个 progress：0.05/0.5 走完整 4 条链，1.0 是定格帧（源层回退）。
_EQUIVALENCE_PROGRESS = (0.05, 0.5, 1.0)


def gpu_renderer(ctx, batch: bool):
    """bench 里「gpu」那一列的帧源：默认是逐帧路径，--batch 换成整段批处理。"""
    if batch:
        return GpuGoldBatchRenderer(ctx["layers"], ctx["assets"], ffmpeg=ctx["ffmpeg"])
    return gpu_gold.GpuGoldRenderer(ctx["layers"], ctx["assets"])


def per_frame_bench(ctx, spec, batch: bool = False) -> dict:
    """两种帧源各跑 3 帧：先确认量级，再决定要不要等 90 帧烘焙。CPU 是 4 线程吞吐。"""
    from dataclasses import replace

    probe = replace(spec, preview_progress=(0.1, 0.5, 1.0))
    renderers = {"cpu": CpuNumpyRenderer(ctx["layers"], ctx["assets"]),
                 "gpu": gpu_renderer(ctx, batch)}
    result = {}
    for name, renderer in renderers.items():
        started = time.perf_counter()
        images = list(renderer.frames(ctx["preset"], probe))
        elapsed = time.perf_counter() - started
        if not images or any(image is None for image in images):
            raise SystemExit(f"{renderer.name} 出帧失败")
        result[name] = {"sec_per_frame": elapsed / len(images), "total_sec": elapsed}
    return result


def batch_vs_frame(ctx, spec) -> dict:
    """整段批处理 vs 逐帧 GPU（同参数、同画布）：预乘/合成域比，定格帧要求逐字节相等。"""
    from dataclasses import replace

    probe = replace(spec, preview_progress=_EQUIVALENCE_PROGRESS)
    batch = list(GpuGoldBatchRenderer(ctx["layers"], ctx["assets"],
                                      ffmpeg=ctx["ffmpeg"]).frames(ctx["preset"], probe))
    frame = list(gpu_gold.GpuGoldRenderer(ctx["layers"], ctx["assets"]).frames(
        ctx["preset"], probe))
    if len(batch) != len(_EQUIVALENCE_PROGRESS) or len(frame) != len(_EQUIVALENCE_PROGRESS):
        raise SystemExit("等价性对比出帧数不对")
    diffs, exact = [], []
    for got, ref in zip(batch, frame):
        composed = np.abs(got[:, :, :3] * got[:, :, 3:4] - ref[:, :, :3] * ref[:, :, 3:4])
        diffs.append({"max": float(composed.max() * 255.0),
                      "mean": float(composed.mean() * 255.0)})
        exact.append(bool(np.array_equal(got, ref)))
    return {"progress": list(_EQUIVALENCE_PROGRESS), "composed": diffs, "bitwise": exact,
            "note": ("逐像素差在预乘/合成域算（观感口径）：两条 8bit 辉光链各有 1 LSB "
                     "浮点尾差，材料上最多叠成 2/255；progress=1.0 走源层回退，必须逐字节相等。")}


def _call_times(root, name, width, height, hook, calls):
    """对同一张输入 PNG 跑 calls 次 shader，返回每次秒数（含 PNG 编解码）。"""
    source, target = root / f"{name}_in.png", root / f"{name}_out.png"
    gpu_rgba.write_rgba_png(source, np.full((height, width, 4), 0.5, np.float32))
    times = []
    for _ in range(calls):
        started = time.perf_counter()
        if not gpu_shader.run_png_shader(source, target, hook):
            raise SystemExit("libplacebo shader 调用失败")
        times.append(time.perf_counter() - started)
    return times


def libplacebo_bench(ctx, roi, canvas, calls=3) -> dict:
    """拆一次 shader 调用：固定开销（32×32）→ 随像素增长 → 辉光计算。"""
    from server.infra.render import gold_effect

    preset = ctx["preset"]
    width, height = roi[2] - roi[0], roi[3] - roi[1]
    identity = ("//!HOOK MAIN\n//!BIND HOOKED\n"
                "vec4 hook() { return HOOKED_tex(HOOKED_pos); }")
    glow_hook = gpu_gold.deep_glow_hook(
        preset, gold_effect._radius(preset, "outer", 0.5),
        gold_effect._intensity(preset, "outer", 0.5),
        preset.params["glow"]["outer"]["tint"],
        canvas[0], canvas[1], blend=False, roi_px=(width, height))
    with tempfile.TemporaryDirectory(prefix="bench-libplacebo-") as folder:
        root = Path(folder)
        tiny = _call_times(root, "tiny", 32, 32, identity, calls)
        full = _call_times(root, "roi", width, height, identity, calls)
        glow = _call_times(root, "glow", width, height, glow_hook, calls)
    fixed = statistics.median(tiny)
    return {"calls_per_frame": 4, "identity_tiny_sec": tiny, "identity_roi_sec": full,
            "deep_glow_call_sec": glow, "fixed_per_call_sec": fixed,
            "fixed_per_frame_sec": fixed * 4,
            "roi_extra_per_call_sec": statistics.median(full) - fixed,
            "glow_extra_per_call_sec": statistics.median(glow) - fixed}
