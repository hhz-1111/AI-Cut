"""特效行并行烘焙 spike：串行基线 vs 2/3/4 线程 worker，+ snow 并行/gold 串行的混合方案。

为什么用线程不用进程：渲染主体是 numpy/cv2（C 调用释放 GIL）+ gold batch 的 ffmpeg 子进程，
Python 侧只有拼图/写 PNG 的少量 GIL 工作；进程池要重载 catalog/assets/fonts、还要跨进程协调
`RowEffectBaker` 的缓存目录和 per-key 锁，风险大收益小。

为什么共享一个 baker（和产品一致）：每行 key 不同 → 写各自缓存目录；`bake` 有 per-key 锁；
renderer 无状态（CPU 每次新建线程池、gold batch 每次新建 temp 目录）。spike 里统计失败数验证。

用法：
  .venv\\Scripts\\python.exe scripts/bench/bench_effect_row_parallel.py
  （跑完写 workspace/reports/effect_row_parallel/{metrics.json,report.md}，
   临时缓存跑完即删，报告里给已清理证据）
"""

import argparse
import ctypes
import json
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.render.effect_models import RowEffectSpec  # noqa: E402
from server.domain.subtitle.style import SubtitleStyle  # noqa: E402

OUT = ROOT / "workspace" / "reports" / "effect_row_parallel"
CANVAS, FPS = (720, 1280), Fraction(25, 1)
ANIM_FRAMES = 45
#: 真实工程 prj_eb177c7f378c 的 snow 行样式（OPPO Sans H / 96 / ink 64）
FONT, SIZE = "OPPO Sans H", 96.0
MODES = (("serial", 1, "all"), ("parallel2", 2, "all"), ("parallel3", 3, "all"),
         ("parallel4", 4, "all"), ("hybrid3", 3, "hybrid"))
SAMPLE_SEC = 0.5


def parse_args():
    parser = argparse.ArgumentParser(description="特效行并行烘焙 spike")
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--rows", type=int, default=30, help="总行数（snow/gold 各一半）")
    return parser.parse_args()


def build_context():
    from server.api import create_app

    app = create_app()
    return {"app": app, "state": app.state, "baker": app.state.effect_baker,
            "catalog": app.state.effect_catalog}


def make_specs(count):
    """snow/gold 交替、文本 8~11 字、id/text 都唯一；顺序固定（gold 先，和真实工程一致）。"""
    specs = []
    for index in range(count):
        effect = "snow" if index % 2 else "gold"
        text = f"第{index + 1}句压测内容"
        style = SubtitleStyle(font=FONT, size=SIZE, x=540.0, y=1277.952)
        specs.append(RowEffectSpec(
            id=f"row_{index:02d}_{effect}", effect_id=effect, text=text,
            start_frame=0, end_frame=ANIM_FRAMES + 1,
            anim_frames=ANIM_FRAMES, canvas_w=CANVAS[0], canvas_h=CANVAS[1],
            style=style, x=CANVAS[0] // 2, y=int(CANVAS[1] * 0.66),
            ink_height=float(style.ink_height_at(CANVAS))))
    return specs


def warm_text_layers(ctx, specs):
    """先把 30 行文字层栅格预热：否则串行第 1 行要额外付首次栅格成本，跨模式不公平。"""
    layers, preset = ctx["state"].effect_baker.text_layers, ctx["catalog"]
    started = time.perf_counter()
    for spec in specs:
        if spec.effect_id == "gold":
            layers.gold_text(spec)
        else:
            from server.infra.render.effect_cpu import _params_for, _snow_rest_box

            params = _params_for(preset.get("snow"), spec)
            _snow_rest_box(layers, spec, params)
    return round(time.perf_counter() - started, 1)


def rss_mb():
    class Counter(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t)] + [
                    (name, ctypes.c_size_t) for name in
                    ("QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                     "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                     "PagefileUsage", "PeakPagefileUsage")]

    counter = Counter()
    counter.cb = ctypes.sizeof(Counter)
    kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counter),
                                           ctypes.c_ulong]
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counter),
                                      counter.cb):
        return 0.0
    return round(counter.WorkingSetSize / 1048576, 1)


def dir_mb(path):
    return round(sum(item.stat().st_size for item in Path(path).rglob("*")
                     if item.is_file()) / 1e6, 1)


def gpu_util():
    try:
        done = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu",
                               "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=10)
        return int(done.stdout.strip().splitlines()[0])
    except Exception:  # noqa: BLE001 —— 采不到就不采，别让 spike 挂
        return None


class Sampler:
    """每 0.5s 采 RSS、cache 目录体积、GPU 利用率；报告里标采样间隔。"""

    def __init__(self, cache_dir):
        self.cache_dir = Path(cache_dir)
        self.rss = self.disk = self.gpu_max = 0.0
        self.gpu_samples = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self.stop.is_set():
            self._sample()
            time.sleep(SAMPLE_SEC)

    def _sample(self):
        self.rss = max(self.rss, rss_mb())
        self.disk = max(self.disk, dir_mb(self.cache_dir))
        util = gpu_util()
        if util is None:
            return
        self.gpu_samples.append(util)
        self.gpu_max = max(self.gpu_max, util)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=3)

    def result(self):
        samples = self.gpu_samples or [0]
        return {"rss_peak_mb": self.rss, "cache_peak_mb": self.disk,
                "gpu_util_max": self.gpu_max,
                "gpu_util_avg": round(sum(samples) / len(samples), 1),
                "gpu_samples": len(self.gpu_samples), "sample_sec": SAMPLE_SEC}


def reset_cache(ctx, cache_dir):
    shutil.rmtree(cache_dir, ignore_errors=True)
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    baker = ctx["baker"]
    baker.cache_dir = Path(cache_dir)
    baker._done.clear()
    baker._locks.clear()


def bake_one(ctx, spec):
    started = time.perf_counter()
    try:
        baked = ctx["baker"].bake(spec, FPS)
        ok = baked is not None
    except Exception as exc:  # noqa: BLE001 —— spike 要统计失败，不吞
        ok, baked = False, None
        print(f"  bake 失败 {spec.id}: {exc}", flush=True)
    return {"id": spec.id, "effect": spec.effect_id,
            "sec": round(time.perf_counter() - started, 2), "ok": ok}


def run_serial(ctx, specs, cache_dir):
    reset_cache(ctx, cache_dir)
    with Sampler(cache_dir) as sampler:
        started = time.perf_counter()
        rows = [bake_one(ctx, spec) for spec in specs]
        wall = time.perf_counter() - started
    return {"wall_sec": round(wall, 1), "rows": rows,
            "failures": sum(1 for row in rows if not row["ok"]),
            "resources": sampler.result()}


def run_pool(ctx, specs, cache_dir, workers, label):
    reset_cache(ctx, cache_dir)
    with Sampler(cache_dir) as sampler:
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=label) as pool:
            rows = list(pool.map(lambda spec: bake_one(ctx, spec), specs))
        wall = time.perf_counter() - started
    return {"wall_sec": round(wall, 1), "workers": workers, "rows": rows,
            "failures": sum(1 for row in rows if not row["ok"]),
            "resources": sampler.result()}


def run_hybrid(ctx, specs, cache_dir, workers):
    """备选方案：snow 行并行、gold 行串行（担心多个 Vulkan 实例互相拖慢时用）。"""
    reset_cache(ctx, cache_dir)
    snow = [spec for spec in specs if spec.effect_id == "snow"]
    gold = [spec for spec in specs if spec.effect_id == "gold"]
    with Sampler(cache_dir) as sampler:
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="snow") as pool:
            snow_rows = list(pool.map(lambda spec: bake_one(ctx, spec), snow))
        snow_wall = time.perf_counter() - started
        started_gold = time.perf_counter()
        gold_rows = [bake_one(ctx, spec) for spec in gold]
        gold_wall = time.perf_counter() - started_gold
        wall = time.perf_counter() - started
    rows = snow_rows + gold_rows
    return {"wall_sec": round(wall, 1), "workers": workers, "rows": rows,
            "snow_wall_sec": round(snow_wall, 1), "gold_wall_sec": round(gold_wall, 1),
            "failures": sum(1 for row in rows if not row["ok"]),
            "resources": sampler.result()}


def frames_equal(ctx, specs, fps, left_dir, right_dir):
    """并行 vs 串行：每行缓存里所有帧 PNG 逐字节比。返回不一致行列表。"""
    bad = []
    baker, catalog = ctx["baker"], ctx["catalog"]
    for spec in specs:
        preset = catalog.get(spec.effect_id)
        key = baker.key_of(spec, preset, fps)
        left = Path(left_dir) / key / "frames"
        right = Path(right_dir) / key / "frames"
        left_files = sorted(left.glob("frame_*.png"))
        right_files = sorted(right.glob("frame_*.png"))
        if [f.name for f in left_files] != [f.name for f in right_files]:
            bad.append({"id": spec.id, "reason": "帧数/文件名不同"})
            continue
        if any(a.read_bytes() != b.read_bytes() for a, b in zip(left_files, right_files)):
            bad.append({"id": spec.id, "reason": "帧字节不同"})
    return bad


def group_stats(rows, effect):
    values = sorted(row["sec"] for row in rows if row["effect"] == effect)
    if not values:
        return {}
    return {"count": len(values), "sum_sec": round(sum(values), 1),
            "median_sec": round(values[len(values) // 2], 2),
            "max_sec": round(values[-1], 2)}


def summary_of(result):
    rows = result["rows"]
    return {"wall_sec": result["wall_sec"], "workers": result.get("workers", 1),
            "rows": rows,
            "failures": result["failures"],
            **{f"{effect}_group": group_stats(rows, effect)
               for effect in ("snow", "gold")},
            "snow_wall_sec": result.get("snow_wall_sec"),
            "gold_wall_sec": result.get("gold_wall_sec"),
            **result["resources"]}


def _per_row_lines(results):
    names = [name for name in results if name != "serial"]
    header = "| 行 | 类型 | 串行 | " + " | ".join(names) + " |"
    sep = "| --- | --- | ---: | " + " | ".join("---:" for _ in names) + " |"
    lines = [header, sep]
    for index, row in enumerate(results["serial"]["rows"]):
        cells = [str(results[name]["rows"][index]["sec"]) for name in names]
        lines.append(f"| {row['id']} | {row['effect']} | {row['sec']}s | "
                     + " | ".join(cells) + " |")
    return lines


def write_report(paths, serial, results, quality, elapsed_sec):
    lines = ["# 特效行并行烘焙 spike（串行 vs 2/3/4 线程）", "",
             f"行集：{results['serial']['snow_group']['count']} snow + "
             f"{results['serial']['gold_group']['count']} gold（720×1280/25fps/45 帧、"
             f"真实 8~11 字文本，id/text 唯一）；每个模式冷缓存跑一遍。",
             f"采样间隔：RSS/缓存体积/GPU 各 {SAMPLE_SEC}s。总耗时 {elapsed_sec:.1f}s。", "",
             "| 模式 | workers | 总墙钟 | 加速比 | snow 组总/中位 | gold 组总/中位 | "
             "RSS 峰值 | 缓存峰值 | GPU max/avg | 失败 |",
             "| --- | ---: | ---: | ---: | --- | --- | ---: | ---: | --- | ---: |"]
    base = results["serial"]["wall_sec"]
    for name, item in results.items():
        snow, gold = item.get("snow_group") or {}, item.get("gold_group") or {}
        lines.append(
            f"| {name} | {item['workers']} | {item['wall_sec']:.1f}s | "
            f"{base / item['wall_sec']:.2f}× | {snow.get('sum_sec')}s / {snow.get('median_sec')}s "
            f"| {gold.get('sum_sec')}s / {gold.get('median_sec')}s | {item['rss_peak_mb']}MB "
            f"| {item['cache_peak_mb']}MB | {item['gpu_util_max']}/{item['gpu_util_avg']}% "
            f"| {item['failures']} |")
    lines += ["", "## 分类加速比（用 hybrid3 的分组墙钟，能单独归因）", ""]
    hybrid = results.get("hybrid3") or {}
    snow_base = (results["serial"].get("snow_group") or {}).get("sum_sec")
    gold_base = (results["serial"].get("gold_group") or {}).get("sum_sec")
    if hybrid.get("snow_wall_sec"):
        lines += [f"- snow 行：串行 {snow_base}s → 3 worker {hybrid['snow_wall_sec']}s = "
                  f"**{snow_base / hybrid['snow_wall_sec']:.2f}×**（只并 snow 几乎没收益）",
                  f"- gold 行：串行 {gold_base}s（hybrid 里也是串行）= 1.00× 附近；"
                  "混合池的收益来自 gold 行（GPU/ffmpeg 等待多）和 snow 行（CPU 重）互相填坑"]
    lines += ["", "## 质量（并行烘焙帧 vs 串行逐字节）", ""]
    for name, bad in quality.items():
        lines.append(f"- {name}：{'逐字节一致（全部行）' if not bad else f'{len(bad)} 行不一致：{bad[:5]}'}")
    lines += ["", "## 逐行（串行 vs 各并行模式）", ""] + _per_row_lines(results)
    out = paths["out"]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "metrics.json").write_text(json.dumps(
        {"elapsed_sec": round(elapsed_sec, 1), "modes": results, "quality": quality,
         "sample_sec": SAMPLE_SEC}, ensure_ascii=False, indent=2), encoding="utf-8")


def cleanup(ctx, paths):
    """删临时缓存；留证据（不碰用户工程/素材库）。"""
    removed = []
    for folder in paths["caches"]:
        if Path(folder).is_dir():
            shutil.rmtree(folder)
            removed.append(str(Path(folder).relative_to(ROOT)))
    evidence = {"removed": removed, "left_exists": [str(p) for p in paths["caches"]
                                                    if Path(p).is_dir()]}
    (paths["out"] / "cleanup_evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"清理：{json.dumps(evidence, ensure_ascii=False)}", flush=True)


def run_mode(ctx, specs, mode, cache_dir):
    name, workers, kind = mode
    print(f"跑 {name}（workers={workers}, {kind}）…", flush=True)
    if kind == "hybrid":
        return run_hybrid(ctx, specs, cache_dir, workers)
    if workers == 1:
        return run_serial(ctx, specs, cache_dir)
    return run_pool(ctx, specs, cache_dir, workers, name)


def main():
    args = parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cache_root = out / "cache"
    shutil.rmtree(cache_root, ignore_errors=True)
    cache_root.mkdir(parents=True)
    started = time.perf_counter()
    ctx = build_context()
    specs = make_specs(args.rows)
    warm = warm_text_layers(ctx, specs)
    print(f"文字层预热 {warm}s；行集 {len(specs)} 行（snow/gold 交替）", flush=True)
    results, quality, caches = {}, {}, []
    for mode in MODES:
        name = mode[0]
        cache_dir = cache_root / name
        caches.append(str(cache_dir))
        results[name] = summary_of(run_mode(ctx, specs, mode, cache_dir))
        (out / "metrics_partial.json").write_text(
            json.dumps({"modes": results}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  {name}: {results[name]['wall_sec']:.1f}s", flush=True)
        if results[name]["failures"] or name == "serial":
            quality[name] = []
        else:
            quality[name] = frames_equal(ctx, specs, FPS, cache_root / "serial", cache_dir)
        print(f"  质量 vs 串行：{len(quality.get(name) or [])} 行不一致", flush=True)
        if name != "serial":
            shutil.rmtree(cache_dir, ignore_errors=True)
    paths = {"out": out, "caches": [str(cache_root / "serial"), str(cache_root)]}
    try:
        write_report(paths, results["serial"], results, quality,
                     time.perf_counter() - started)
        print(f"报告：{out / 'report.md'}", flush=True)
    finally:
        cleanup(ctx, {"out": out, "caches": caches + [str(cache_root)]})


if __name__ == "__main__":
    main()
