"""WebGL2 Phase 1 spike 的 fixture 导出：CPU 材质基准 + 文字层纹理 + 每帧标量。

为什么单独写这个脚本：Phase 1 只搬「材质段」（文字层→RGB 分离→水平模糊→7 级辉光→
扫光/屏合），粒子层不搬。`effect_parity.py` 导出的烘焙帧含雪花粒子，拿它比 MAE 是
范围冲突，不是精度失败。所以这里走生产代码路径减粒子：

  premultiply → rgb_separation → horizontal_blur → blend → 放回整画布 → to_straight

用的全是 `snow_effect` 里的原函数（不重写材质逻辑，否则等于拿预期当基准）；
唯一省掉的是 `render_snow` 最后那步 `over(canvas, sprite)`。含粒子的完整 CPU 帧也
导一份，只作参考数字、不当验收。

用法：
  python scripts/bench/gl_fixtures.py --out workspace/reports/gl_preview
  python scripts/bench/gl_fixtures.py --contact --dir workspace/reports/gl_preview

产物（只落 workspace/reports/gl_preview/fixtures/，不进仓库）：
  text_XX.rgba       文字层 ROI 裁剪（直通 alpha RGBA8，浏览器当纹理）
  cpu_XX.rgba        材质段 CPU 基准（整画布直通 alpha RGBA8）
  cpu_full_XX.rgba   含粒子的完整 CPU 帧（仅参考）
  frame_XX.json      这一帧的 ROI/框/模糊 taps/辉光因子/扫光参数
  *.png              给 contact.png 用的人眼图
"""

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps"))

from server.api import create_app  # noqa: E402
from server.domain.render.effect_models import RowEffectSpec  # noqa: E402
from server.domain.subtitle import SubtitleStyle  # noqa: E402
from server.infra.render import snow_effect as se  # noqa: E402
from server.infra.render.effect_cpu import _params_for, _snow_rest_box  # noqa: E402
from server.infra.render.effect_params import curve_value  # noqa: E402

CANVAS = (360, 640)
FPS = Fraction(30, 1)
PROGRESS = (0.15, 0.5, 0.85)
TEXT = "冰雪测试"
#: SubtitleStyle 的 x/y/size 都以 1080×1920 为基准（`scaled_values` 按画布高缩放）；
#: 这里换算成 360×640 画布正中偏下：中心 (180, 448)，字墨迹高 40px。
REF_INK = 120.0
INK_HEIGHT = REF_INK * CANVAS[1] / 1920.0


def _spec() -> RowEffectSpec:
    return RowEffectSpec(
        id="gl_parity_snow", effect_id="snow", text=TEXT,
        start_frame=0, end_frame=90, anim_frames=3,
        canvas_w=CANVAS[0], canvas_h=CANVAS[1],
        style=SubtitleStyle(size=REF_INK, x=540.0, y=1344.0),
        x=CANVAS[0] // 2, y=CANVAS[1] * 0.7, ink_height=INK_HEIGHT,
        preview_progress=PROGRESS)


def _material_frame(preset, text_rgba, roi, local_box, progress):
    """复刻 `render_snow` 的材质段（同函数、同顺序），跳过粒子层。"""
    x0, y0, x1, y1 = roi
    canvas_w, canvas_h = text_rgba.shape[1], text_rgba.shape[0]
    premul = se.premultiply(text_rgba[y0:y1, x0:x1])
    separated = se.rgb_separation(preset, premul, local_box, progress)
    blurred = se.horizontal_blur(preset, separated, local_box, canvas_w, progress)
    material = se.blend(preset, blurred, local_box, canvas_w, canvas_h, progress)
    canvas = np.zeros((canvas_h, canvas_w, 4), np.float32)
    canvas[y0:y1, x0:x1] = material
    return se.to_straight(canvas)


def _u8(values: np.ndarray) -> np.ndarray:
    """浮点 0~1 → uint8（四舍五入，和 GL 写 RGBA8 的取整口径一致）。"""
    return np.floor(np.clip(values, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def _write_png(path: Path, straight: np.ndarray) -> None:
    bgra = _u8(straight)[:, :, [2, 1, 0, 3]]
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buffer = cv2.imencode(".png", bgra)
    if not ok:
        raise SystemExit(f"PNG 编码失败：{path}")
    path.write_bytes(buffer.tobytes())


def _taps(weights: list[float], center_weight: float, step_px: float):
    """把 CPU 的「位移高斯」折叠成 (center, [[shift, weight]])，权重按总和归一。

    重复 shift 合并成一项——和 CPU `gaussian_axis` 的 dict 折叠等价（浮点加法顺序
    差 1e-8 级，可忽略）。shift<=0 的项 CPU 会丢掉但仍计入 total，这里照做。
    """
    total = float(center_weight) + 2.0 * float(sum(weights))
    merged: dict[int, float] = {}
    for index, weight in enumerate(weights):
        shift = int(round((index + 1) * step_px))
        if shift > 0:
            merged[shift] = merged.get(shift, 0.0) + float(weight) / total
    taps = [[shift, weight] for shift, weight in sorted(merged.items())]
    return float(center_weight) / total, taps


def _blur_params(preset, progress: float) -> dict:
    cfg = preset.params["text"]["blur"]
    strength = se._strength(preset, progress)
    step_px = float(cfg["steps"]) * CANVAS[0] / float(cfg["ref_width"])
    count = int(np.floor(max(strength, 0.0)))
    weights = [se._norm_pdf(index / strength * 13.0, 4.0) for index in range(1, count + 1)]
    center, taps = _taps(weights, se._norm_pdf(0.0, 4.0), step_px)
    return {"center": center, "taps": taps, "strength": strength, "stepPx": step_px}


def _glow_params(preset, progress: float) -> dict:
    glow = preset.params["text"]["glow"]
    levels = [_glow_level(level) for level in glow["levels"]]
    return {"gamma": float(glow["gamma"]), "rtScale": float(se.GLOW_RT_SCALE),
            "levels": levels,
            "outer": _glow_layer(glow["outer"], se._glow_intensity(preset, "outer", progress)),
            "inner": _glow_layer(glow["inner"], se._glow_intensity(preset, "inner", progress))}


def _glow_level(level) -> dict:
    samples = int(level["samples"])
    weights = [se._norm_pdf(pos / samples * 16.0, 4.0) for pos in range(1, samples + 1)]
    step_px = float(level["down_sample"]) * float(se.GLOW_RT_SCALE)
    center, taps = _taps(weights, se._norm_pdf(0.0, 4.0), step_px)
    return {"downSample": float(level["down_sample"]), "samples": samples,
            "stepPx": step_px, "center": center, "taps": taps}


def _glow_layer(config, intensity: float) -> dict:
    """`getGlowCol` 的 factor 和 tint；factor 用固定 2.4 指数（和 CPU 一致）。"""
    return {"factor": max(intensity * 0.5, 0.0) ** (1.0 / 2.4),
            "tint": [float(value) for value in config["tint"]]}


def _frame_json(index: int, progress: float, preset, local_box) -> dict:
    box_width = max(local_box[2] - local_box[0], 1)
    box_height = max(local_box[3] - local_box[1], 1)
    separation = preset.params["text"]["rgb_separation"]
    curve = preset.curves[separation["curve"]]
    amount = curve_value(curve, progress * curve.all_frame) * float(separation["scale"])
    offset = 0.1 * amount * box_width
    sweep = preset.params["text"]["sweep"]
    return {
        "index": index, "progress": progress,
        "canvas": [CANVAS[0], CANVAS[1]],
        "box": [int(value) for value in local_box],
        "rgbSeparation": {"shiftRed": int(round(offset)), "shiftBlue": int(round(-offset))},
        "blur": _blur_params(preset, progress),
        "glow": _glow_params(preset, progress),
        "sweep": {"offset": float(se.curve(preset, sweep["curve"], progress)),
                  "scaleStart": float(sweep["scale_start"]),
                  "boxWidth": box_width, "boxHeight": box_height},
    }


def export(target: Path) -> dict:
    app = create_app()
    baker = app.state.effect_baker
    if not baker.available():
        raise SystemExit(f"本机特效烘焙不可用：{baker.reason()}")
    scene = _scene(app)
    folder = target / "fixtures"
    folder.mkdir(parents=True, exist_ok=True)
    frames = [_export_one(folder, index, progress, scene)
              for index, progress in enumerate(PROGRESS)]
    manifest = {"canvas": [CANVAS[0], CANVAS[1]], "progress": list(PROGRESS),
                "roi": [int(value) for value in scene["roi"]], "frames": frames}
    _write_json(folder / "manifest.json", manifest)
    print(f"fixture 已写到 {folder}")
    return manifest


def _scene(app) -> dict:
    """把这一行特效的所有上下文一次算好：预设/规格/文字层器/资产/ROI/框。"""
    preset = app.state.effect_catalog.get("snow")
    spec = _spec()
    params = _params_for(preset, spec)
    layers = app.state.effect_baker.text_layers
    rest_box = _snow_rest_box(layers, spec, params)
    if rest_box is None:
        raise SystemExit("文字层是空的，导不出 fixture")
    roi = se.expand_box(rest_box, se.GLOW_MARGIN, CANVAS[0], CANVAS[1])
    local_box = (rest_box[0] - roi[0], rest_box[1] - roi[1],
                 rest_box[2] - roi[0], rest_box[3] - roi[1])
    return {"preset": preset, "spec": spec, "params": params, "layers": layers,
            "assets": app.state.effect_assets, "restBox": rest_box,
            "roi": roi, "localBox": local_box}


def _export_one(folder: Path, index: int, progress: float, scene: dict) -> dict:
    preset, roi, local_box = scene["preset"], scene["roi"], scene["localBox"]
    text = scene["layers"].snow_text(scene["spec"], scene["params"], progress)
    if text is None:
        raise SystemExit(f"progress={progress} 的文字层生成失败")
    x0, y0, x1, y1 = roi
    crop = text[y0:y1, x0:x1]
    material = _material_frame(preset, text, roi, local_box, progress)
    complete = se.render_snow(preset, scene["assets"], text, index, len(PROGRESS),
                              scene["restBox"], progress)
    frame = _frame_json(index, progress, preset, local_box)
    frame["text"] = {"file": f"text_{index:02d}.rgba", "width": x1 - x0, "height": y1 - y0}
    names = {"text": frame["text"]["file"], "cpu": f"cpu_{index:02d}.rgba",
             "cpuFull": f"cpu_full_{index:02d}.rgba"}
    for key, image in (("text", crop), ("cpu", material), ("cpuFull", complete)):
        (folder / names[key]).write_bytes(np.ascontiguousarray(_u8(image)).tobytes())
        _write_png(folder / f"{key}_{index:02d}.png", image)
    _write_json(folder / f"frame_{index:02d}.json", frame)
    return {"index": index, "progress": progress, "json": f"frame_{index:02d}.json", **names}


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def _contact(folder: Path) -> None:
    """接触表按「黑底合成」显示：直通 RGB 在 alpha≈0 处是放大后的噪点，看它没意义。"""
    shots = folder / "shots"
    rows = []
    for index in range(len(PROGRESS)):
        cpu = cv2.imread(str(shots / f"cpu_{index:02d}.png"), cv2.IMREAD_UNCHANGED)
        web = cv2.imread(str(shots / f"gl_{index:02d}.png"), cv2.IMREAD_UNCHANGED)
        if cpu is None or web is None:
            raise SystemExit(f"contact 缺图：shots/cpu_{index:02d}.png 或 gl_{index:02d}.png")
        rows.append([_label(_composite(cpu), f"CPU material p={PROGRESS[index]}"),
                     _label(_composite(web), "WebGL2"),
                     _label(_diff_image(cpu, web), "diff x8")])
    canvas = np.vstack([np.hstack(row) for row in rows])
    target = folder / "contact.png"
    if not cv2.imwrite(str(target), canvas):
        raise SystemExit(f"contact.png 写失败：{target}")
    print(f"contact 已写到 {target}")


def _composite(image: np.ndarray) -> np.ndarray:
    """直通 RGBA → 黑底合成后的 BGR（和 MAE 口径一致）。"""
    alpha = image[:, :, 3:4].astype(np.float32) / 255.0
    rgb = image[:, :, :3].astype(np.float32) * alpha
    return np.clip(rgb, 0, 255).astype(np.uint8)


def _diff_image(cpu: np.ndarray, web: np.ndarray) -> np.ndarray:
    """黑底合成后的差图 ×8，放大才看得清 <3/255 的差别。"""
    diff = np.abs(_composite(cpu).astype(np.float32) - _composite(web).astype(np.float32))
    return np.clip(diff * 8.0, 0, 255).astype(np.uint8)


def _label(image: np.ndarray, text: str) -> np.ndarray:
    out = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR) if image.shape[2] == 4 else image.copy()
    cv2.putText(out, text, (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 1,
                cv2.LINE_AA)
    return cv2.copyMakeBorder(out, 30, 0, 0, 0, cv2.BORDER_CONSTANT, value=(20, 20, 20))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="fixture 输出目录（会建 fixtures/ 子目录）")
    parser.add_argument("--contact", action="store_true", help="拼接触表")
    parser.add_argument("--dir", help="报告目录（contact 用）")
    parser.add_argument("--force", action="store_true", help="已存在也重导")
    args = parser.parse_args()
    if args.contact:
        _contact(Path(args.dir or "."))
        return
    if not args.out:
        raise SystemExit("要么 --out 导 fixture，要么 --contact 拼接触表")
    target = Path(args.out)
    if (target / "fixtures" / "manifest.json").is_file() and not args.force:
        print(f"fixture 已存在，跳过：{target / 'fixtures'}（要重导加 --force）")
        return
    export(target)


if __name__ == "__main__":
    main()
