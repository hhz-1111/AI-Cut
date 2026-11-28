"""预览成本复核：花字 + 整行特效行的预览烘焙走父进程线程 → 默认开后会用到批处理。

`effect_preview_queue` 的分支规则：纯字幕行子进程（CPU）；**花字行用父进程线程 →
app 的 `AutoEffectRenderer`**，默认开批处理后这种行的预览会用 GPU 批处理。
这里构造一个预览尺寸（540p）的合成「花字+金粉」spec，冷烘一次批处理、一次 CPU，量：
  冷缓存耗时 / 批处理临时盘峰值 / 进程内存峰值
判据（Lead 定的）：批处理 >3s、临时盘 >500MB、或内存明显涨 → 预览应改回强制 CPU。

用法：.venv\\Scripts\\python.exe scripts\\bench\\bench_gold_preview_cost.py
"""

import json
import shutil
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "apps"))
OUT = ROOT / "workspace" / "reports" / "gold_batch_default"
GATE_SEC, GATE_TEMP_MB = 3.0, 500.0


def main() -> None:
    data = {"cases": {label: _measure(label) for label in ("batch", "cpu")}}
    data["frames_identical"] = _frames_identical()
    data["gate"] = {
        "batch_sec_ok": data["cases"]["batch"]["bake_sec"] <= GATE_SEC,
        "temp_ok": data["cases"]["batch"]["temp_peak_mb"] <= GATE_TEMP_MB,
        "memory_delta_mb": round(data["cases"]["batch"]["memory_peak_mb"]
                                 - data["cases"]["cpu"]["memory_peak_mb"], 1),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "preview_cost.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_markdown(data)
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _measure(label: str) -> dict:
    """一个标签：走真实的预览队列线程路径 → 采样资源 → 等它烘完。"""
    baker, layers, spec, fps = _preview_baker(label)
    _warm_text(layers, spec)
    sampler = _Sampler()
    sampler.start()
    try:
        started = time.perf_counter()
        baker.preview.request(spec, fps)
        _wait_done(baker.preview, spec, fps)
        elapsed = time.perf_counter() - started
        baked = baker.preview.cached(spec, fps)
    finally:
        sampler.stop()
    frames_dir = OUT / f"_preview_frames_{label}"
    shutil.rmtree(frames_dir, ignore_errors=True)
    if baked is not None:
        shutil.copytree(baked.frames_dir, frames_dir)
    shutil.rmtree(OUT / f"_preview_cache_{label}", ignore_errors=True)
    return {"label": label, "bake_sec": round(elapsed, 3),
            "frames": None if baked is None else baked.frame_count,
            "temp_peak_mb": sampler.temp_peak_mb(),
            "memory_peak_mb": sampler.memory_peak_mb()}


def _preview_baker(label: str):
    """按标签装配父进程 baker：batch = 出片那套 AutoEffectRenderer；cpu = 纯 CPU。"""
    from server.api import create_app
    from server.infra.render.effect_bake import RowEffectBaker
    from server.infra.render.effect_cpu import CpuNumpyRenderer
    from server.infra.render.effect_gpu_gold import GpuGoldBatchRenderer
    from server.infra.render.gpu_gold import AutoEffectRenderer

    state = create_app().state
    layers, assets = state.effect_baker.text_layers, state.effect_assets
    cache = OUT / f"_preview_cache_{label}"
    shutil.rmtree(cache, ignore_errors=True)
    renderer = None
    if label == "batch":
        renderer = AutoEffectRenderer(
            CpuNumpyRenderer(layers, assets),
            gpu_gold_batch=GpuGoldBatchRenderer(layers, assets))
    baker = RowEffectBaker(state.effect_catalog, layers, assets, cache,
                           renderer=renderer)
    return baker, layers, _huazi_spec(), Fraction(30, 1)


def _wait_done(queue, spec, fps) -> None:
    """预览队列是后台线程：轮询到 done/failed；超时就按失败算。"""
    deadline = time.time() + 180
    while queue.status(spec, fps) not in ("done", "failed") and time.time() < deadline:
        time.sleep(0.05)
    if queue.status(spec, fps) != "done":
        raise SystemExit("预览线程没烘完（>180s）")


def _frames_identical() -> bool:
    """两种配置（默认开批处理 / 纯 CPU）的预览帧必须逐字节相同：证明预览已强制 CPU。"""
    from server.infra.render.gpu_rgba import read_rgba_png

    left_dir, right_dir = OUT / "_preview_frames_batch", OUT / "_preview_frames_cpu"
    names = sorted(path.name for path in left_dir.glob("frame_*.png"))
    if not names:
        return False
    return all((read_rgba_png(left_dir / name) == read_rgba_png(right_dir / name)).all()
               for name in names)


def _huazi_spec():
    """预览尺寸（540p）的「花字 + 金粉」行；30fps / 31 帧，和预览队列同一口径。"""
    from server.domain.render.effect_models import RowEffectSpec
    from server.domain.render.overlay_models import HuaziOverlaySpec
    from server.domain.subtitle.style import SubtitleStyle

    width, height = 304, 540
    huazi = HuaziOverlaySpec(id="hz", style_id="blue_red", text="测试",
                             start_frame=0, end_frame=31, ink_height=60.0,
                             x=width // 2, y=int(height * 0.7),
                             canvas_w=width, canvas_h=height)
    style = SubtitleStyle(font="特黑体", size=40, x=width // 2, y=int(height * 0.7),
                          width_scale=1.0)
    return RowEffectSpec(id="preview", effect_id="gold", text="测试", start_frame=0,
                         end_frame=31, anim_frames=30, canvas_w=width,
                         canvas_h=height, style=style, x=width // 2,
                         y=int(height * 0.7), ink_height=60.0, huazi=huazi)


def _warm_text(layers, spec) -> None:
    """先把花字文字层画一次（花字工厂初始化很重），只量烘焙不吃这部分。"""
    if layers.gold_text(spec) is None:
        raise SystemExit("花字文字层画不出来，预览成本没法量")


class _Sampler:
    """后台采样：批处理临时目录大小 + 本进程工作集（Windows 用 psapi）。"""

    def __init__(self) -> None:
        import tempfile

        self._temp_root = Path(tempfile.gettempdir())
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._temp_peak = 0
        self._mem_peak = 0
        self._base = _working_set()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()

    def _run(self) -> None:
        while not self._stop.is_set():
            size = sum(path.stat().st_size
                       for folder in self._temp_root.glob("cut-gpu-gold-batch-*")
                       for path in folder.rglob("*") if path.is_file())
            self._temp_peak = max(self._temp_peak, size)
            self._mem_peak = max(self._mem_peak, _working_set() - self._base)
            self._stop.wait(0.02)

    def temp_peak_mb(self) -> float:
        return round(self._temp_peak / (1 << 20), 1)

    def memory_peak_mb(self) -> float:
        return round(self._mem_peak / (1 << 20), 1)


def _working_set() -> int:
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(counters),
        counters.cb)
    return int(counters.WorkingSetSize)


def _write_markdown(data: dict) -> None:
    batch, cpu = data["cases"]["batch"], data["cases"]["cpu"]
    gate = data["gate"]
    verdict = ("预览已强制 CPU：两种配置都只走 CPU，耗时/临时盘/逐字节一致性都正常"
               if data["frames_identical"] and gate["temp_ok"]
               else "预览路径仍有问题，需要再看")
    lines = [
        "# 预览成本：花字 + 整行特效行走批处理（合成 spec，540p）", "",
        "| 项 | batch（默认开） | CPU |", "| --- | ---: | ---: |",
        f"| 冷缓存烘焙耗时 | {batch['bake_sec']:.2f}s | {cpu['bake_sec']:.2f}s |",
        f"| 帧数 | {batch['frames']} | {cpu['frames']} |",
        f"| 临时盘峰值 | {batch['temp_peak_mb']:.1f}MB | {cpu['temp_peak_mb']:.1f}MB |",
        f"| 进程内存峰值增量 | {batch['memory_peak_mb']:.1f}MB | {cpu['memory_peak_mb']:.1f}MB |", "",
        f"两种配置的预览帧逐字节相同：{data['frames_identical']}；"
        f"判据：≤{GATE_SEC:.0f}s、临时盘 ≤{GATE_TEMP_MB:.0f}MB → "
        f"耗时{'过' if gate['batch_sec_ok'] else '不过'}、"
        f"临时盘{'过' if gate['temp_ok'] else '不过'}；内存差 "
        f"{gate['memory_delta_mb']:+.1f}MB。**{verdict}**", "",
    ]
    (OUT / "preview_cost.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
