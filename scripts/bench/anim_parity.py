"""金粉飘落 / 冰雪飘动 vs 剪映参考片的逐帧对比（一条命令、可复跑）。
`python scripts/bench/anim_parity.py [--effects gold,snow] [--no-video] [--force-ref]`
口径详见 docs/ANIM_PARITY_2026-11-12.md：参考片原生分辨率；直通 alpha 叠黑底后
逐帧比 MAE / SSIM（BT.601 luma、11×11 高斯 σ=1.5、C1=1e-4、C2=9e-4、range=1）/
可见 footprint IoU。映射写死在 anim_parity_ref.MAPS：金粉 p=f/45、冰雪 p=f/90
（冰雪 91..118 定格，f119 参考片异常排除），拟合残差进 metrics。
"""
import argparse
import json
import sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.api import create_app  # noqa: E402
from server.domain.render.effect_models import RowEffectSpec  # noqa: E402
from server.infra.render import gold_effect  # noqa: E402
from server.infra.render import snow_effect as se  # noqa: E402
from server.infra.render.effect_cpu import _params_for, _snow_rest_box  # noqa: E402
from golden_01031_ref import read_frame, read_rgba, write_image, write_rgba  # noqa: E402
import anim_parity_metrics as met  # noqa: E402
import anim_parity_ref as refmod  # noqa: E402
OUT = ROOT / "workspace/reports/anim_parity"
TEXT, FONT = "默认文本", "特黑体"
PREVIEW = (640, 360)
#: 联系表：动画段均匀 8 帧 + 最差帧
CONTACT_COUNT = 8


def main() -> int:
    args = parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    app = create_app()
    summary = {}
    for effect in args.effects.split(","):
        effect = effect.strip()
        if effect not in ("gold", "snow"):
            raise SystemExit(f"不认识的 effect：{effect}（只支持 gold/snow）")
        summary[effect] = run_effect(app, effect, out, args)
    path = out / "summary.json"
    merged = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    merged.update(summary)
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    print(json.dumps({name: {k: value for k, value in item.items()
                             if k in ("anim", "hold", "gate")}
                      for name, item in summary.items()},
                     ensure_ascii=False, indent=1))
    return 0


def parse_args():
    parser = argparse.ArgumentParser(description="gold/snow vs 剪映参考片逐帧对比")
    parser.add_argument("--effects", default="gold,snow")
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--force-ref", action="store_true")
    parser.add_argument("--no-video", action="store_true")
    return parser.parse_args()


def run_effect(app, effect: str, out: Path, args) -> dict:
    folder = out / effect
    folder.mkdir(parents=True, exist_ok=True)
    video = Path(refmod.DEFAULT_GOLD_REF if effect == "gold" else refmod.DEFAULT_SNOW_REF)
    ref = refmod.load_reference(effect, video, folder / "ref_cache", args.force_ref)
    ctx = _context(app, effect, ref, folder)
    anim_rows, anim_b = _anim_rows(ctx, ref)
    hold_rows, hold_b = _hold_rows(ctx, ref)
    summary = {
        "effect": effect, "reference": str(video), "canvas": list(ref["canvas"]),
        "fps": str(ref["fps"]), "frame_count": ref["frame_count"],
        "mapping": ref["map"], "hold_check": ref["hold"],
        "calibration": ctx["calibration"],
        "font_layer": ctx["font_layer"],
        "anim": met.summarize(anim_rows), "hold": met.summarize(hold_rows),
        "rows": anim_rows, "hold_rows": hold_rows,
    }
    if anim_b:
        summary["anim_B"] = met.summarize(anim_b)
        summary["hold_B"] = met.summarize(hold_b)
        summary["rows_B"] = anim_b
    if ctx.get("mapping_fit"):
        summary["mapping_fit"] = ctx["mapping_fit"]
    summary["effect_region"] = _effect_region(ctx, ref)
    summary["preview_consistency"] = _preview_consistency(ctx, ref, folder)
    summary["gate"] = met.gate({"anim_B": summary.get("anim_B", summary["anim"])})
    if anim_b:
        summary["gate_A"] = met.gate({"anim": summary["anim"]})
    if not args.no_video:
        _video_pass(ctx, ref, folder, summary)
    else:
        _contact_only(ctx, ref, folder, summary)
    met.write_json(folder / "metrics.json", summary)
    print(f"[{effect}] anim {summary['anim']['frames']} 帧 "
          f"MAE 均值 {summary['anim']['mae_mean']} / 最差 {summary['anim']['mae_max']}；"
          f"SSIM 均值 {summary['anim']['ssim_mean']} / 最差 {summary['anim']['ssim_min']}")
    if "anim_B" in summary:
        print(f"[{effect}] B 隔离字体：MAE 均值 {summary['anim_B']['mae_mean']} / "
              f"最差 {summary['anim_B']['mae_max']}；SSIM 均值 "
              f"{summary['anim_B']['ssim_mean']} / 最差 {summary['anim_B']['ssim_min']}")
    return summary


def _context(app, effect: str, ref: dict, folder: Path) -> dict:
    """装配生产 CPU 渲染的输入：标定字体、参考文字层、参数/花字/素材。"""
    canvas = ref["canvas"]
    preset = app.state.effect_catalog.get(effect)
    assets = app.state.effect_assets
    missing = assets.missing(preset)
    if missing:
        raise SystemExit(f"{effect} 序列素材没导入：{'、'.join(missing)}")
    style, text_ours = refmod.calibrate_style(
        app.state.effect_text, canvas, ref["hold_text_box"], TEXT, FONT)
    text_ref = read_rgba(folder / "ref_cache" / "hold_text.png")
    calibration = {"text": TEXT, "font": FONT, "canvas": list(canvas),
                   "style": {"size": round(style.size, 3), "x": round(style.x, 3),
                             "y": round(style.y, 3),
                             "width_scale": style.width_scale},
                   "target_box": ref["hold_text_box"]}
    font_layer = met.font_layer(text_ours, text_ref)
    ctx = {"effect": effect, "canvas": canvas, "preset": preset, "assets": assets,
           "style": style, "texts": {"A": text_ours, "B": text_ref},
           "layers": app.state.effect_baker.text_layers,
           "app_baker": app.state.effect_baker,
           "calibration": calibration, "font_layer": font_layer,
           "snow": None, "mapping_fit": None, "preview_texts": {}}
    if effect == "snow":
        ctx.update(_snow_state(app, ctx, ref))
        spec = ctx["snow"]["spec"]
        ctx["layers_text"] = (lambda progress, s=spec:
                              ctx["layers"].snow_text(s, ctx["snow"]["params"], progress))
        ctx["mapping_fit"] = _fit_snow(ctx, ref)
    return ctx


def _snow_state(app, ctx: dict, ref: dict) -> dict:
    """冰雪：生产 spec → params → 整行框；逐帧文字层由生产 snow_text 生成。"""
    mapping = ref["map"]
    style = ctx["style"]
    canvas = ctx["canvas"]
    _, _, _, _, x, y = style.scaled_values(canvas)
    spec = RowEffectSpec(
        id="parity_snow", effect_id="snow", text=TEXT,
        start_frame=0, end_frame=mapping["span"] + 1,
        anim_frames=mapping["span"], canvas_w=canvas[0], canvas_h=canvas[1],
        style=style, x=x, y=y, ink_height=style.ink_height_at(canvas))
    params = _params_for(ctx["preset"], spec)
    rest = _snow_rest_box(app.state.effect_baker.text_layers, spec, params)
    if rest is None:
        raise SystemExit("冰雪整行框算不出来（文字层是空的？）")
    return {"snow": {"spec": spec, "params": params, "rest": rest}}


def _fit_snow(ctx: dict, ref: dict) -> dict:
    """拟合钟：p=(f-a)/b，验证写死的 p=f/90；残差和候选前 5 进 metrics。"""
    grid = np.arange(0.0, 1.0001, 0.01)
    small = []
    for progress in grid:
        rgba = _render(ctx, float(progress))[0]
        small.append(refmod.downsample(met.composed(rgba), factor=4))
    ref_small = [refmod.downsample(read_frame(path), factor=4)
                 for path in ref["paths"]]
    return refmod.fit_mapping(ref_small, grid, np.array(small), ref["map"])


def _render(ctx: dict, progress: float):
    """生产 CPU 一帧：返回 (直通 RGBA, 文字层 alpha)。"""
    if ctx["effect"] == "gold":
        text = ctx["texts"]["A"]
        return gold_effect.render_gold(ctx["preset"], ctx["assets"], text, 0, 1,
                                       progress), text[:, :, 3]
    snow = ctx["snow"]
    text = ctx["layers_text"](progress)
    rgba = se.render_snow(ctx["preset"], ctx["assets"], text, 0, 1,
                          snow["rest"], progress)
    return rgba, text[:, :, 3]


def _render_with_text(ctx: dict, progress: float, text: np.ndarray):
    """给定文字层渲染（金粉 B 口径 / 冰雪静态文字估算用）。"""
    if ctx["effect"] == "gold":
        return gold_effect.render_gold(ctx["preset"], ctx["assets"], text, 0, 1,
                                       progress), text[:, :, 3]
    return se.render_snow(ctx["preset"], ctx["assets"], text, 0, 1,
                          ctx["snow"]["rest"], progress), text[:, :, 3]


def _anim_rows(ctx: dict, ref: dict):
    """返回 (A 行, B 行)；B 只有金粉有（参考文字层当输入，隔离字体）。"""
    mapping = ref["map"]
    start, span = mapping["start"], mapping["span"]
    rows, rows_b = [], []
    for frame in range(start, start + span + 1):
        progress = (frame - start) / float(span)
        ref_rgb = read_frame(ref["paths"][frame])
        ours, alpha = _render(ctx, progress)
        row = {"frame": frame, "progress": round(progress, 4),
               "kind": "anim", **met.frame_metrics(ref_rgb, ours)}
        if ctx["effect"] == "snow":
            row.update(met.effect_region_metrics(ref_rgb, ours, alpha))
        rows.append(row)
        if ctx["effect"] == "gold":
            alone, _ = _render_with_text(ctx, progress, ctx["texts"]["B"])
            rows_b.append({"frame": frame, "progress": round(progress, 4),
                           "kind": "anim", **met.frame_metrics(ref_rgb, alone)})
    return rows, rows_b


def _hold_rows(ctx: dict, ref: dict):
    mapping = ref["map"]
    rows, rows_b = [], []
    for frame in range(mapping["hold_start"], mapping["hold_end"] + 1):
        ref_rgb = read_frame(ref["paths"][frame])
        ours, _ = _render(ctx, 1.0)
        rows.append({"frame": frame, "progress": 1.0, "kind": "hold",
                     **met.frame_metrics(ref_rgb, ours)})
        if ctx["effect"] == "gold":
            alone, _ = _render_with_text(ctx, 1.0, ctx["texts"]["B"])
            rows_b.append({"frame": frame, "progress": 1.0, "kind": "hold",
                           **met.frame_metrics(ref_rgb, alone)})
    return rows, rows_b


def _effect_region(ctx: dict, ref: dict) -> dict:
    """冰雪「效果本身」估算：只在前景并集、且离字形 ≥13px 的区域算 MAE/SSIM。"""
    mapping = ref["map"]
    rows, static_rows = [], []
    for frame in range(mapping["start"], mapping["start"] + mapping["span"] + 1, 5):
        progress = (frame - mapping["start"]) / float(mapping["span"])
        ref_rgb = read_frame(ref["paths"][frame])
        ours, alpha = _render(ctx, progress)
        row = {"frame": frame, "progress": round(progress, 4),
               **met.effect_region_metrics(ref_rgb, ours, alpha)}
        rows.append(row)
        if ctx["effect"] == "snow" and progress >= 0.8:
            static, _ = _render_with_text(ctx, progress, ctx["texts"]["B"])
            static_rows.append({"frame": frame, "progress": round(progress, 4),
                                **met.frame_metrics(ref_rgb, static)})
    result = {"rows": rows,
              "mae_effect_mean": round(float(np.mean([row["mae_effect"]
                                                      for row in rows])), 3),
              "note": "冰雪逐字入场无法把参考文字层当静态输入；此栏抠掉字形附近 "
                      "13px，只量辉光/粒子，作为『效果本身』的近似证据"}
    if static_rows:
        result["static_ref_text_estimate"] = {
            "rows": static_rows, "summary": met.summarize(static_rows),
            "note": "参考定格文字层当静态输入；会丢掉部分逐字运动，只作下界估算"}
    return result


def _preview_consistency(ctx: dict, ref: dict, folder: Path) -> dict:
    """真 RowEffectBaker 烘焙（预览分辨率）vs 直接 CPU 渲染：≤1 LSB。"""
    app_baker = ctx["app_baker"]
    canvas = PREVIEW
    style = ctx["style"]
    _, _, _, _, x, y = style.scaled_values(canvas)
    anim_frames = 5
    spec = RowEffectSpec(
        id="parity_preview", effect_id=ctx["effect"], text=TEXT,
        start_frame=0, end_frame=anim_frames + 1, anim_frames=anim_frames,
        canvas_w=canvas[0], canvas_h=canvas[1], style=style, x=x, y=y,
        ink_height=style.ink_height_at(canvas))
    cache = folder / "bake_cache"
    app_baker.cache_dir = cache
    baked = app_baker.bake(spec, ref["fps"])
    if baked is None:
        return {"error": "预览链路烘焙失败", "pass": False}
    diffs = []
    for index in range(baked.frame_count):
        baked_rgba = read_rgba(baked.frame_path(index))
        progress = index / float(anim_frames)
        direct = _render_preview(ctx, spec, progress)[0]
        diff = np.abs(np.round(baked_rgba * 255) - np.round(direct * 255))
        diffs.append({"frame": index, "progress": round(progress, 4),
                      "max_lsb": int(diff.max()), "mean_lsb": float(diff.mean())})
    return {"rows": diffs,
            "pass": all(row["max_lsb"] <= 1 for row in diffs),
            "note": "baked 是 PNG 截断量化；直接渲染是 float，允许 ≤1 LSB"}


def _render_preview(ctx: dict, spec: RowEffectSpec, progress: float):
    """预览分辨率（360p）的生产 CPU 渲染；文字层用和出片同一套生成。"""
    if ctx["effect"] == "gold":
        key = f"bake_{spec.id}"
        text = ctx["preview_texts"].get(key)
        if text is None:
            text = ctx["layers"].gold_text(spec)
            ctx["preview_texts"][key] = text
        return gold_effect.render_gold(ctx["preset"], ctx["assets"], text, 0, 1,
                                       progress), text[:, :, 3]
    params = _params_for(ctx["preset"], spec)
    rest = _snow_rest_box(ctx["layers"], spec, params)
    text = ctx["layers"].snow_text(spec, params, progress)
    rgba = se.render_snow(ctx["preset"], ctx["assets"], text, 0, 1, rest, progress)
    return rgba, text[:, :, 3]


def _video_pass(ctx: dict, ref: dict, folder: Path, summary: dict) -> None:
    mapping = ref["map"]
    width, height = ref["canvas"]
    fps = 30
    total = ref["frame_count"] - len(mapping["excluded"])
    compare = met.VideoWriter(folder / "compare.mp4", (width * 2, height), fps)
    flicker = met.VideoWriter(folder / "flicker.mp4", (width, height), fps)
    diff = met.VideoWriter(folder / "diff.mp4", (width, height), fps)
    preview = met.VideoWriter(folder / "preview_vs_ref.mp4", (width * 2, height), fps)
    selected = _contact_frames(mapping, summary["anim"])
    frames = [frame for frame in range(ref["frame_count"])
              if frame not in mapping["excluded"]]
    contacts = []
    try:
        for order, frame in enumerate(frames):
            ref_rgb = read_frame(ref["paths"][frame])
            if mapping["start"] <= frame <= mapping["start"] + mapping["span"]:
                progress = (frame - mapping["start"]) / float(mapping["span"])
            else:
                progress = 1.0
            ours, _ = _render(ctx, progress)
            ours_rgb = np.clip(met.composed(ours), 0, 1)
            compare.write(met.side_by_side(ours_rgb, ref_rgb, frame))
            flicker.write(met.flicker_frame([ours_rgb, ref_rgb], order, frame))
            diff.write(met.diff_frame(ref_rgb, ours, frame))
            preview.write(met.preview_side_by_side(
                _preview_frame(ctx, ref, frame, progress), ref_rgb, frame))
            if frame in selected:
                contacts.append({"frame": frame, "progress": progress,
                                 "ours": ours_rgb, "ref": ref_rgb,
                                 "diff": met.diff_image(ref_rgb, ours)})
    finally:
        for writer in (compare, flicker, diff, preview):
            writer.close()
    met.write_contact(contacts, folder / "contact.png")
    _save_worst(ctx, ref, folder, summary["anim"])
    summary["videos"] = {name: str(folder / f"{name}.mp4")
                         for name in ("compare", "flicker", "diff", "preview_vs_ref")}
    summary["contact"] = str(folder / "contact.png")


def _contact_frames(mapping: dict, anim_summary: dict) -> list[int]:
    start, span = mapping["start"], mapping["span"]
    picks = {start + round(span * i / (CONTACT_COUNT - 1)) for i in range(CONTACT_COUNT)}
    picks.add(int(anim_summary.get("worst_frame", start)))
    return sorted(picks)


def _preview_frame(ctx: dict, ref: dict, frame: int, progress: float) -> np.ndarray:
    if "preview_spec" not in ctx:
        ctx["preview_spec"] = _preview_spec(ctx)
    spec = ctx["preview_spec"]
    rgba, _ = _render_preview(ctx, spec, progress)
    return met.composed(rgba)


def _preview_spec(ctx: dict) -> RowEffectSpec:
    style = ctx["style"]
    _, _, _, _, x, y = style.scaled_values(PREVIEW)
    spec = RowEffectSpec(
        id="parity_preview_video", effect_id=ctx["effect"], text=TEXT,
        start_frame=0, end_frame=1, anim_frames=1, canvas_w=PREVIEW[0],
        canvas_h=PREVIEW[1], style=style, x=x, y=y,
        ink_height=style.ink_height_at(PREVIEW))
    return spec


def _save_worst(ctx: dict, ref: dict, folder: Path, anim: dict) -> None:
    frame = int(anim.get("worst_frame", 0))
    progress = anim.get("worst_progress") or 0.0
    ref_rgb = read_frame(ref["paths"][frame])
    ours, _ = _render(ctx, progress)
    ours_rgb = np.clip(met.composed(ours), 0, 1)
    write_image(folder / f"worst_f{frame:03d}_triple.png",
                np.concatenate([met._u8(ours_rgb), met._u8(ref_rgb),
                                met._u8(met.diff_image(ref_rgb, ours))], axis=1))
    box = anim.get("roi_box")
    if box:
        x0, y0, x1, y1 = box
        crop = np.concatenate([met._u8(ours_rgb[y0:y1, x0:x1]),
                               met._u8(ref_rgb[y0:y1, x0:x1])], axis=1)
        write_image(folder / f"worst_f{frame:03d}_crop.png", crop)


def _contact_only(ctx: dict, ref: dict, folder: Path, summary: dict) -> None:
    mapping = ref["map"]
    selected = _contact_frames(mapping, summary["anim"])
    items = []
    for frame in selected:
        progress = (frame - mapping["start"]) / float(mapping["span"])
        ref_rgb = read_frame(ref["paths"][frame])
        ours, _ = _render(ctx, progress)
        items.append({"frame": frame, "progress": progress,
                      "ours": np.clip(met.composed(ours), 0, 1),
                      "ref": ref_rgb, "diff": met.diff_image(ref_rgb, ours)})
    met.write_contact(items, folder / "contact.png")
    _save_worst(ctx, ref, folder, summary["anim"])


if __name__ == "__main__":
    raise SystemExit(main())
