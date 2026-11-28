"""EP-09 10 分钟长片压测的共享件：临时素材合成、时间轴构造、资源采样、state 读写。

为什么单独一个文件：`bench_longfilm_10min.py` 只该管"跑哪些阶段/怎么收口"，这些
"造测试数据 / 量进程和磁盘"的活是另一个理由，也方便以后别的压测复用（AGENTS §2.3）。

时间轴按用户口径**直接写** `duration_frames = 18000 @30fps`（源片 600s），
不经过 `apply_source` —— 那条链路 task-26 正在改，压测不参与、不互相踩。
"""

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.media import find_ffmpeg, find_ffprobe  # noqa: E402

#: 默认 10 分钟；5 分钟对照/降级用 LONGFILM_MINUTES=5 + LONGFILM_OUT 指到单独目录。
MINUTES = int(os.environ.get("LONGFILM_MINUTES", "10"))
FPS = 30
CANVAS, FRAMES = (720, 1280), MINUTES * 60 * FPS
OUT = ROOT / "workspace" / "reports" / os.environ.get("LONGFILM_OUT", "longfilm_10min")
TEMP_LIB, PROJECT_TITLE = "_perf10min", "长片压测10min-临时"
SOURCE_CLIP = ROOT / "workspace" / "library" / "sample_v01.mp4"
#: 真实工程 prj_eb177c7f378c（57.8s）：23 行字幕 / 10 空镜 / 3 特效行 → 10 分钟按 ×10.4
#: 比例基准固定 600s（10 分钟片的真实比例）；5 分钟对照按同一比例缩半。
REFERENCE_SEC = 600
N_SUBTITLES, N_BROLLS, N_EFFECTS = 240, 104, 30
SEGMENT = (900, 1650)  # 中断测试用 25s 段（含特效行）


def load_state():
    path = OUT / "state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save_state(data):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "state.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                    encoding="utf-8")


def context():
    from server.api import create_app

    app = create_app()
    return {"state": app.state, "ffmpeg": str(find_ffmpeg())}


def run(args, timeout=7200):
    started = time.perf_counter()
    done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise SystemExit(f"命令失败：{' '.join(map(str, args))}\n{done.stderr[-800:]}")
    return time.perf_counter() - started


def probe(path):
    done = subprocess.run(
        [str(find_ffprobe()), "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,r_frame_rate,nb_frames", "-of", "json", str(path)],
        capture_output=True, text=True, check=True)
    stream = json.loads(done.stdout)["streams"][0]
    return {"width": stream["width"], "height": stream["height"],
            "fps": stream["r_frame_rate"], "frames": int(stream.get("nb_frames") or 0),
            "mb": round(Path(path).stat().st_size / 1e6, 1)}


def dir_mb(path):
    total = 0
    for item in Path(path).rglob("*"):
        if item.is_file():
            total += item.stat().st_size
    return round(total / 1e6, 1)


def rss_mb():
    """当前进程工作集（MB）；Windows 没有 psutil，用 psapi。"""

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


def instrument_export(state):
    """给导出时的烘焙/批处理套计数，返回 (记录表, 还原函数)。"""
    baker = state.effect_baker
    bakes, batches = [], []
    original_bake = baker.bake
    batch = getattr(baker.renderer, "gpu_gold_batch", None)
    original_frames = batch.frames if batch is not None else None

    def bake_counted(spec, fps):
        started = time.perf_counter()
        result = original_bake(spec, fps)
        bakes.append({"effect": spec.effect_id, "frames": spec.anim_frames + 1,
                      "sec": round(time.perf_counter() - started, 2),
                      "ok": result is not None})
        return result

    def frames_counted(preset, spec):
        count = 0
        for frame in original_frames(preset, spec):
            count += 1
            yield frame
        batches.append({"effect": spec.effect_id, "frames": count})

    baker.bake = bake_counted
    if batch is not None:
        batch.frames = frames_counted

    def restore():
        baker.bake = original_bake
        if batch is not None:
            batch.frames = original_frames

    return (bakes, batches), restore


def sample_export(dirs, work):
    """跑 work()，同时每 0.2s 采一次进程内存 + 指定目录体积峰值。"""
    peak = {"rss": 0.0, "disk": 0.0}
    base = sum(dir_mb(item) for item in dirs)
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            peak["rss"] = max(peak["rss"], rss_mb())
            peak["disk"] = max(peak["disk"], sum(dir_mb(item) for item in dirs) - base)
            time.sleep(0.2)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    started = time.perf_counter()
    try:
        result = work()
    finally:
        stop.set()
        thread.join(timeout=2)
    return result, time.perf_counter() - started, peak


def build_asset(state):
    """H.264 合成 600s 源片：循环现有 720×1280 素材（带音轨），放进临时库目录。"""
    root = Path(state.config.library_dir)
    target = root / TEMP_LIB / f"{MINUTES}min_720p.mp4"
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        run([str(find_ffmpeg()), "-y", "-hide_banner", "-loglevel", "error",
             "-stream_loop", "9", "-i", str(SOURCE_CLIP), "-t", str(MINUTES * 60),
             "-r", str(FPS), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
             "-movflags", "+faststart", str(target)])
    # 素材 id 用 posix 分隔符：库扫描出来的是 "a/b" 不是 Windows 的 "a\b"
    return target.relative_to(root).with_suffix("").as_posix()


def material_ids(state):
    from server.domain.video.project import is_material

    return [entry.asset_id for entry in state.library_factory([]).entries()
            if is_material(entry.project, entry.category, state.config.projects)]


def timeline_of(asset_id, seconds):
    """真实比例：每秒 0.4 行字幕（每 8 行一条 snow/gold）、每秒约 1 个空镜点。

    600s 时正好是 240 行字幕 / 30 行特效 / 104 段空镜；子工程（48s）按同比例缩。
    """
    frames = seconds * FPS
    count = max(1, int(round(seconds * N_SUBTITLES / REFERENCE_SEC)))
    effects = max(1, int(N_EFFECTS * seconds / REFERENCE_SEC))
    starts = [int(index * frames / count) for index in range(count)]
    lines = []
    for index, start in enumerate(starts):
        line = {"id": f"se_{index}", "start_frame": start,
                "end_frame": starts[index + 1] if index + 1 < len(starts) else frames,
                "text": f"第{index + 1}句压测内容"}  # 真实口播行长度（8~11 字）：超长行会撑爆逐字缓存
        if index % 8 == 0 and index // 8 < effects:
            line["animation"] = {"preset": "snow_in" if index % 16 else "gold_in"}
        lines.append(line)
    brolls, step = [], max(1, frames // max(1, int(N_BROLLS * seconds / REFERENCE_SEC)))
    for index in range(max(1, int(N_BROLLS * seconds / REFERENCE_SEC))):
        start = index * step + 7
        if start + 20 >= frames:
            break
        brolls.append({"id": f"br_{index}", "start_frame": start,
                       "end_frame": min(start + min(step - 14, 60), frames)})
    return {"schema_version": "2.0", "project_id": "", "fps": str(FPS),
            "duration_frames": frames,
            "canvas": {"w": CANVAS[0], "h": CANVAS[1], "bg": "#000000"},
            "base": {"asset_id": asset_id, "in_frame": 0, "out_frame": frames},
            "brolls": brolls, "subtitles": {"enabled": True, "lines": lines},
            "audio_tracks": []}


def attach_materials(timeline, state):
    """空镜素材从真实库里轮取（真实比例的空镜段数量）。"""
    materials = material_ids(state)
    for index, broll in enumerate(timeline["brolls"]):
        broll["asset"] = {"asset_id": materials[index % len(materials)]}
        broll["fit"] = {"mode": "cover_crop"}
    return timeline
