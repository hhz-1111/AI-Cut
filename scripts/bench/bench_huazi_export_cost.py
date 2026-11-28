"""花字出片 GPU 的收益评估：量花字在导出墙钟里到底占多少（评估用，不改产品代码）。

用法：
  .venv\\Scripts\\python.exe scripts/bench/bench_huazi_export_cost.py            # A+B 全跑（约 10 分钟）
  .venv\\Scripts\\python.exe scripts/bench/bench_huazi_export_cost.py --phases real
  .venv\\Scripts\\python.exe scripts/bench/bench_huazi_export_cost.py --keep     # 留中间产物（排查用）

产物：`workspace/reports/huazi_export_cost/metrics.json` + stdout 汇总。
为什么全用临时目录：花字/特效缓存都是产品目录，压测往里写会让下一次真实导出的命中率和
磁盘预算失真；用户工程 `prj_eb177c7f378c` 只读 `project.json`，导出到临时目录。

成本拆解口径（回答"GPU 能省哪一截"）：master = 前缀母版（ffmpeg drawtext +
distanceTransform，逐字做，GPU 出片省不掉）；row_png = 整行合成；bake = 动画逐帧+编码。
"""

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(HERE))

#: 5 分钟工程：和 LONGFILM_10MIN 的 5 分钟版同尺度，单行成本能直接和 snow 7.5s/gold 6.4s 比。
os.environ.setdefault("LONGFILM_MINUTES", "5")
os.environ.setdefault("LONGFILM_OUT", "huazi_export_cost/harness")

import longfilm_harness as harness  # noqa: E402

OUT = ROOT / "workspace" / "reports" / "huazi_export_cost"
WORK = OUT / "work"
TEMP_LIB = ROOT / "workspace" / "library" / "_perf10min"
#: 用户真实工程：57.8s / 25fps / 720×1280 / 23 行字幕 / 2 行独立花字（第 3 行花字是特效行文字层）。
REAL_PROJECT = "prj_eb177c7f378c"
SYNTH_SECONDS = 300
HZ_PLAIN, HZ_ANIM = 10, 10
PLAIN_STYLES = ("blue_red", "yellow", "red3d")
ANIM_STYLE, ANIM_PRESET, ANIM_FRAMES = "orange_crack", "wave_in", 15
#: LONGFILM_10MIN 实测：5 分钟工程 15 行雪/金粉冷烘 95.6s（本脚本不放特效行，另算进去）。
EFFECT_5MIN_COLD_SEC = 95.6


class Tally:
    """一次导出的花字计时：按"行"记，母版单独累加（它会发生在行之外）。

    行是可嵌套的：动画烘焙内部会调 `factory(overlay)` 取整行图（`_line_crop`），
    所以用栈，不能只放一个 `current`。
    """

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.master_all = 0.0
        self.stack: list[dict] = []

    def begin(self, kind: str, text: str) -> dict:
        row = {"kind": kind, "text": text, "master": 0.0, "sec": 0.0}
        self.stack.append(row)
        return row

    def end(self, started: float) -> None:
        row = self.stack.pop()
        row["sec"] = time.perf_counter() - started
        self.rows.append(row)

    def add_master(self, sec: float) -> None:
        self.master_all += sec
        if self.stack:
            self.stack[-1]["master"] += sec

    def summary(self) -> dict:
        # 母版也要算那些"不经过整行 PNG"的：整行特效行的花字文字层只走逐字图，
        # 前缀母版一样要现算，漏掉它 A 组会少算一截（实测 8 字行 ≈3s）。
        other = sum(row["sec"] - row["master"] for row in self.rows)
        return {"rows": len(self.rows),
                "total_sec": round(self.master_all + other, 3),
                "master_sec": round(self.master_all, 3),
                "other_sec": round(other, 3),
                "detail": [{**row, "sec": round(row["sec"], 3),
                            "master": round(row["master"], 3)}
                           for row in self.rows]}


#: 正在计时的导出；`__call__` 只能按类打点，用模块级上下文传。
CURRENT = {"tally": None}


def install_instrumentation() -> None:
    """给 `HuaziOverlayFactory` 打点。

    为什么改类不改实例：`factory(overlay)` 走的是特殊方法查找，只认类型上的 `__call__`，
    实例属性覆盖不掉（第一版这么写，统计一直是 0）。只在本进程的评估脚本里改、不落产品代码。
    """
    from server.infra.render.huazi import HuaziOverlayFactory

    original_master = HuaziOverlayFactory.master_of
    original_call = HuaziOverlayFactory.__call__

    def master_of(self, text, font_file):
        tally = CURRENT["tally"]
        started = time.perf_counter()
        result = original_master(self, text, font_file)
        if tally is not None:
            tally.add_master(time.perf_counter() - started)
        return result

    def call(self, overlay):
        tally = CURRENT["tally"]
        if tally is None:
            return original_call(self, overlay)
        CURRENT["row"] = tally.begin("row_png", overlay.text)
        started = time.perf_counter()
        try:
            return original_call(self, overlay)
        finally:
            CURRENT["row"] = None
            tally.end(started)

    HuaziOverlayFactory.master_of = master_of
    HuaziOverlayFactory.__call__ = call


def timed_bake(baker, tally: Tally):
    """动画烘焙计时；它内部的前缀母版靠 `master_of` 的 CURRENT 归到这一行。"""
    original = baker.bake

    def bake(overlay, preset):
        CURRENT["row"] = tally.begin("bake", overlay.text)
        started = time.perf_counter()
        try:
            return original(overlay, preset)
        finally:
            CURRENT["row"] = None
            tally.end(started)

    baker.bake = bake
    return baker


def build_env(state, work: Path, tally: Tally) -> dict:
    """一次导出用的全套花字/特效依赖，缓存全部落在 work 下（不碰产品缓存）。"""
    from server.infra.render.effect_bake import RowEffectBaker
    from server.infra.render.effect_chars import EffectTextLayers
    from server.infra.render.huazi import HuaziOverlayFactory
    from server.infra.render.huazi_chars import HuaziCharFactory

    cache = work / "huazi_cache"
    factory = HuaziOverlayFactory(state.huazi_catalog, state.config.fonts_dir, cache,
                                  texture_root=state.config.texture_root)
    chars = HuaziCharFactory(factory)
    text_layers = EffectTextLayers(state.effect_text, factory)
    effect_baker = RowEffectBaker(state.effect_catalog, text_layers,
                                  state.effect_assets, work / "effect_cache",
                                  renderer=state.effect_baker.renderer)
    return {"factory": factory, "chars": chars, "effect_baker": effect_baker,
            "tally": tally, "cache": cache}


def export_once(state, timeline, work: Path, env: dict) -> dict:
    """跑一次整片导出，返回墙钟/成片规格/警告。"""
    from server.domain.render.service import render_project
    from server.infra.render import TextureOverlayFactory
    from server.infra.render.huazi_bake import HuaziBaker

    output = work / "out"
    CURRENT["tally"] = env["tally"]
    started = time.perf_counter()
    try:
        result = render_project(
            timeline, output,
            library_factory=state.library_factory, probe=state.probe,
            build_graph=state.build_graph, renderer=state.renderer, fonts=state.fonts,
            style_template=state.style_template,
            animation_catalog=state.animation_catalog,
            texture_factory=TextureOverlayFactory(state.texture_root, work / "textures"),
            huazi_catalog=state.huazi_catalog, huazi_factory=env["factory"],
            huazi_bake_factory=lambda fps: timed_bake(
                HuaziBaker(env["factory"], env["chars"], fps), env["tally"]),
            effect_baker=env["effect_baker"])
        wall = time.perf_counter() - started
    finally:
        CURRENT["tally"] = None
    session = {"wall_sec": round(wall, 1),
               "output": harness.probe(result.output),
               "warnings": [str(item) for item in result.warnings][:6]}
    return session


def measure(state, timeline, work: Path, env: dict, tally: Tally) -> dict:
    """一次导出 + 这一趟的花字计时（tally 每趟一份，别把上一趟的累加进来）。"""
    env["tally"] = tally
    return {**export_once(state, timeline, work, env), "huazi": tally.summary()}


def real_timeline(state):
    """读用户工程时间轴（只读；不改工程、不写它的输出目录）。"""
    from server.domain.timeline import Timeline

    record = state.repository.get(REAL_PROJECT)
    return Timeline.from_dict(record.timeline)


def phase_real(state, data: dict) -> None:
    """A：真实工程。冷（全新实例+空缓存）/ 进程内热 / 换进程热（只吃磁盘缓存）三跑。"""
    timeline = real_timeline(state)
    work = WORK / "real"
    runs = {}
    cold_env = build_env(state, work, Tally())
    runs["cold"] = measure(state, timeline, work, cold_env, Tally())
    print(f"A 冷导出：{runs['cold']['wall_sec']}s / 花字 {runs['cold']['huazi']['total_sec']}s",
          flush=True)
    runs["warm_memory"] = measure(state, timeline, work, cold_env, Tally())
    print(f"A 进程内热导出：{runs['warm_memory']['wall_sec']}s / "
          f"花字 {runs['warm_memory']['huazi']['total_sec']}s", flush=True)
    disk_env = build_env(state, work, Tally())
    runs["warm_disk"] = measure(state, timeline, work, disk_env, Tally())
    print(f"A 换进程热导出：{runs['warm_disk']['wall_sec']}s / "
          f"花字 {runs['warm_disk']['huazi']['total_sec']}s", flush=True)
    text_layer = effect_row_text_layer(state, timeline, work)
    print(f"A 特效行花字文字层：{text_layer}", flush=True)
    data["real"] = {"project": REAL_PROJECT, "runs": runs,
                    "effect_row_text_layer": text_layer,
                    **shares(runs, timeline.duration_frames, timeline.fps)}


def effect_row_text_layer(state, timeline, work: Path) -> dict | None:
    """整行特效行的花字文字层（只走逐字图，不产生整行 PNG）单独量一次。

    这一截混在整行特效的烘焙里，不单量的话 A 组的"花字成本"会偏低。
    """
    from server.domain.render.subtitle_overlays import overlays_of
    from server.infra.render.huazi import HuaziOverlayFactory
    from server.infra.render.huazi_chars import HuaziCharFactory

    canvas = (timeline.canvas["w"], timeline.canvas["h"])
    overlays = overlays_of(timeline, canvas, state.style_template,
                           state.animation_catalog, state.huazi_catalog,
                           effects_usable=True)
    spec = next((item for item in overlays["row_effect"]
                 if item.huazi is not None), None)
    if spec is None:
        return None
    factory = HuaziOverlayFactory(state.huazi_catalog, state.config.fonts_dir,
                                  work / "effect_text_cache",
                                  texture_root=state.config.texture_root)
    started = time.perf_counter()
    sprites = HuaziCharFactory(factory).sprites(spec.huazi)
    return {"text": spec.text, "chars": len(sprites or []),
            "sec": round(time.perf_counter() - started, 3)}


def shares(runs: dict, frames: int, fps) -> dict:
    """两套口径的占比：总耗时/墙钟，以及"只算 GPU 能省的那部分"（母版之外）。"""
    out = {"frames": frames, "fps": str(fps)}
    for label, run in runs.items():
        huazi = run["huazi"]
        wall = run["wall_sec"] or 1.0
        out[label] = {"huazi_sec": huazi["total_sec"],
                      "share_pct": round(huazi["total_sec"] / wall * 100, 2),
                      "gpu_able_pct": round(huazi["other_sec"] / wall * 100, 2)}
    return out


def synth_timeline(state) -> tuple:
    """B：5 分钟工程，120 行字幕里 20 行花字（10 静态 + 10 带动画），不放雪/金粉行。"""
    from server.domain.timeline import Timeline

    asset = harness.build_asset(state)
    raw = harness.timeline_of(asset, SYNTH_SECONDS)
    lines = raw["subtitles"]["lines"]
    for line in lines:
        line.pop("animation", None)
    _assign_huazi(lines)
    raw = harness.attach_materials(raw, state)
    return Timeline.from_dict(raw), raw


def _assign_huazi(lines: list) -> None:
    """均匀挑 20 行：前 10 行静态花字，后 10 行花字 + 入场动画（15 帧 @30fps = 0.5s）。"""
    step = max(1, len(lines) // (HZ_PLAIN + HZ_ANIM))
    picks = [lines[min(index, len(lines) - 1)] for index in range(0, len(lines), step)]
    for order, line in enumerate(picks[:HZ_PLAIN + HZ_ANIM]):
        if order < HZ_PLAIN:
            line["huazi"] = {"style": PLAIN_STYLES[order % len(PLAIN_STYLES)]}
            continue
        line["huazi"] = {"style": ANIM_STYLE}
        line["animation"] = {"preset": ANIM_PRESET, "frames": ANIM_FRAMES}


def _without_huazi(raw: dict) -> dict:
    """对照组：同一工程去掉花字/动画（花字行退化成普通字幕）。"""
    import copy

    plain = copy.deepcopy(raw)
    for line in plain["subtitles"]["lines"]:
        line.pop("huazi", None)
        line.pop("animation", None)
    return plain


def phase_synth(state, data: dict) -> None:
    """B：花字压测。带花字 vs 去花字两次冷导出，差值是花字的真实边际成本。"""
    from server.domain.timeline import Timeline

    timeline, raw = synth_timeline(state)
    work = WORK / "synth"
    env = build_env(state, work, Tally())
    with_huazi = measure(state, timeline, work, env, Tally())
    print(f"B 带花字导出：{with_huazi['wall_sec']}s / "
          f"花字 {with_huazi['huazi']['total_sec']}s", flush=True)
    base_work = WORK / "synth_base"
    base_env = build_env(state, base_work, Tally())
    control = export_once(state, Timeline.from_dict(_without_huazi(raw)), base_work,
                          base_env)
    print(f"B 对照组导出：{control['wall_sec']}s", flush=True)
    huazi_sec = with_huazi["huazi"]["total_sec"]
    wall = with_huazi["wall_sec"] or 1.0
    data["synth"] = {"seconds": SYNTH_SECONDS,
                     "lines": len(raw["subtitles"]["lines"]),
                     "huazi_rows": HZ_PLAIN + HZ_ANIM,
                     "controls": {"with_huazi": with_huazi, "without_huazi": control},
                     "marginal_sec": round(wall - control["wall_sec"], 1),
                     "share_pct": round(huazi_sec / wall * 100, 2),
                     "gpu_able_pct": round(with_huazi["huazi"]["other_sec"] / wall * 100, 2),
                     "share_with_effect_rows_pct": round(
                         huazi_sec / (wall + EFFECT_5MIN_COLD_SEC) * 100, 2)}


def cleanup(data: dict) -> None:
    """删临时素材/缓存/出片；把清理证据留进 metrics.json。"""
    for path in (WORK, TEMP_LIB):
        shutil.rmtree(path, ignore_errors=True)
    data["cleanup"] = {"work_exists": WORK.is_dir(), "temp_lib_exists": TEMP_LIB.is_dir()}


def write_report(data: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "metrics.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nmetrics：{OUT / 'metrics.json'}", flush=True)
    for label, item in _headline(data).items():
        print(f"  {label}: {item}", flush=True)


def _headline(data: dict) -> dict:
    lines = {}
    real = data.get("real") or {}
    if real:
        lines["A 冷（花字秒/墙钟/占比）"] = (
            f"{real['cold']['huazi_sec']}s / {real['runs']['cold']['wall_sec']}s / "
            f"{real['cold']['share_pct']}%")
        lines["A 冷 GPU 可省占比"] = f"{real['cold']['gpu_able_pct']}%"
        lines["A 进程内热"] = f"{real['warm_memory']['huazi_sec']}s"
    synth = data.get("synth") or {}
    if synth:
        lines["B 花字秒/带花字墙钟/占比"] = (
            f"{synth['controls']['with_huazi']['huazi']['total_sec']}s / "
            f"{synth['controls']['with_huazi']['wall_sec']}s / {synth['share_pct']}%")
        lines["B 边际（带-不带）"] = f"{synth['marginal_sec']}s"
        lines["B 含特效行的占比"] = f"{synth['share_with_effect_rows_pct']}%"
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description="花字出片 GPU 收益评估")
    parser.add_argument("--phases", default="real,synth")
    parser.add_argument("--keep", action="store_true", help="不删中间产物")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    from server.api import create_app
    from server.infra.render.gpu import current as gpu_current

    state = create_app().state
    install_instrumentation()
    data = {"generated_by": "scripts/bench/bench_huazi_export_cost.py",
            "gpu_available": gpu_current().available}
    started = time.perf_counter()
    try:
        if "real" in args.phases:
            phase_real(state, data)
        if "synth" in args.phases:
            phase_synth(state, data)
    finally:
        if args.keep:
            data["cleanup"] = {"kept": str(WORK)}
        else:
            cleanup(data)
    data["elapsed_sec"] = round(time.perf_counter() - started, 1)
    write_report(data)


if __name__ == "__main__":
    main()
