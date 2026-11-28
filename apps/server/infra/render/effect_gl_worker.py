"""GL 预览材质材料的生成子进程：`python effect_gl_worker.py <payload.json>`。

为什么要另起进程：文字层栅格（libass/ffmpeg）不是线程安全的，而且很吃 GIL；
预览请求线程里干这个会把整个编辑器拖卡（和 `effect_bake_worker.py` 同一个理由）。

产物落在 `cache/effect/<key>/gl/`（和 2D 烘焙共用 key 目录，prune 脚本按目录整清）：
  text_%04d.png      每帧文字层 ROI 裁剪（直通 alpha 的 RGBA8 PNG，前端当纹理）
  particle_%04d.png  每帧雪花粒子层整画布 PNG（直通 alpha；和出片同一次 `snow_sprites` 调用）
  scalars.json       每帧材质标量（TS `SnowParams` 的形状；用生产函数算，前端不重算曲线）
  manifest.json      canvas/roi/box/frame_count/particles；**最后写**，存在=就绪

粒子为什么在 CPU 生成：形状/位置/序列取帧都是 `snow_effect.snow_sprites` 的高频内容，
搬 GPU 要逐项复刻 quad 几何和采样语义；这里直接复用出片那一次调用，GL 只负责最后的
一次 alpha 复合（`to_straight(over(材质, 粒子))` 的同一代数）。
"""

import json
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np

REPO_APPS = Path(__file__).resolve().parents[3]
if str(REPO_APPS) not in sys.path:
    sys.path.insert(0, str(REPO_APPS))

from server.domain.render.effect_models import RowEffectSpec  # noqa: E402
from server.domain.subtitle import SubtitleStyle  # noqa: E402
from server.infra.render import snow_effect as se  # noqa: E402
from server.infra.render.effect_assets import EffectAssets  # noqa: E402
from server.infra.render.effect_chars import EffectTextLayers  # noqa: E402
from server.infra.render.effect_cpu import _params_for, _snow_rest_box  # noqa: E402
from server.infra.render.effect_gl_material import MATERIAL_REVISION  # noqa: E402
from server.infra.render.effect_params import load_effect_catalog  # noqa: E402
from server.infra.render.effect_text import EffectTextRenderer  # noqa: E402

#: 文字层/粒子帧文件；和 2D 烘焙的 frame_%04d.png 一一对应
TEXT_PATTERN = "text_%04d.png"
PARTICLE_PATTERN = "particle_%04d.png"
GLOW_GAMMA = 2.4


def main(payload_path: str) -> int:
    payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    folder = Path(payload["cache_dir"]) / payload["key"] / "gl"
    shutil.rmtree(folder, ignore_errors=True)
    try:
        manifest = _generate(payload, folder)
    except Exception as exc:  # noqa: BLE001 —— 任何失败都让父进程标记 failed、前端回退 2D
        shutil.rmtree(folder, ignore_errors=True)
        print(f"GL 材质生成失败：{exc}", file=sys.stderr)
        return 1
    _write_json(folder / "manifest.json", manifest)
    return 0


def _generate(payload: dict, folder: Path) -> dict:
    """逐帧写文字层/粒子层 PNG + 标量；返回 manifest（调用方最后写它当就绪标记）。"""
    catalog = load_effect_catalog(payload["catalog_path"])
    preset = catalog.get(payload["effect_id"])
    layers = _layers_of(payload)
    assets = EffectAssets(payload.get("texture_root") or None,
                          payload.get("bundled_root") or None)
    spec = _spec_of(payload)
    params = _params_for(preset, spec)
    rest_box = _snow_rest_box(layers, spec, params)
    if rest_box is None:
        raise ValueError("文字层是空的（这一行没有可画的字）")
    roi = se.expand_box(rest_box, se.GLOW_MARGIN, spec.canvas_w, spec.canvas_h)
    local_box = (rest_box[0] - roi[0], rest_box[1] - roi[1],
                 rest_box[2] - roi[0], rest_box[3] - roi[1])
    total = int(payload["frame_count"])
    levels = _material_levels(preset)
    scalars = [_write_frame(layers, assets, spec, params, preset, frame, rest_box,
                            roi, local_box, levels, folder)
               for frame in range(total)]
    _write_json(folder / "scalars.json", scalars)
    return {"revision": MATERIAL_REVISION,
            "canvas": [spec.canvas_w, spec.canvas_h],
            "roi": [int(value) for value in roi],
            "box": [int(value) for value in local_box],
            "frame_count": total,
            # 粒子层就在这份材料里：前端据此必须合成它，缺图=回退 2D（不能悄悄少一层）
            "particles": True}


def _write_frame(layers, assets, spec, params, preset, frame: int, rest_box, roi,
                 local_box, levels, folder: Path) -> dict:
    """写一帧文字层 + 粒子层 PNG，返回这一帧的材质标量。"""
    progress = _progress_at(spec, frame)
    text = layers.snow_text(spec, params, progress)
    if text is None:
        raise ValueError(f"第 {frame} 帧文字层生成失败")
    crop = text[roi[1]:roi[3], roi[0]:roi[2]]
    if not _write_png(folder / (TEXT_PATTERN % frame), crop):
        raise ValueError(f"第 {frame} 帧文字层 PNG 写失败")
    # 粒子层用和 `render_snow` 最后一步完全相同的调用（同 box/progress/素材）
    sprite = se.snow_sprites(preset, assets, rest_box, spec.canvas_w,
                             spec.canvas_h, progress)
    particle = se.to_straight(np.clip(sprite, 0.0, 1.0))
    if not _write_png(folder / (PARTICLE_PATTERN % frame), particle):
        raise ValueError(f"第 {frame} 帧粒子层 PNG 写失败")
    return _scalars_of(preset, progress, local_box, spec, roi, levels)


def _write_png(path: Path, rgba) -> bool:
    """RGBA float → 四舍五入量化的直通 alpha PNG。

    四舍五入（不是截断）：GL 输入和 CPU 基准差半 LSB 以内；截断会系统性偏低 0~1/255，
    在辉光低 alpha 区把 alpha>8 的边界挪动，IoU 掉一截（Phase 2 踩过）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    straight = np.floor(np.clip(rgba, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    ok, buffer = cv2.imencode(".png", cv2.cvtColor(straight, cv2.COLOR_RGBA2BGRA))
    if not ok:
        return False
    path.write_bytes(buffer.tobytes())
    return True


def _progress_at(spec, frame: int) -> float:
    """和 `CpuNumpyRenderer.frames` 同一个进度序列：预览采样表优先，否则按 anim_frames 等距。"""
    if spec.preview_progress:
        return float(spec.preview_progress[frame])
    if spec.anim_frames <= 0:
        return 1.0
    return frame / float(spec.anim_frames)


def _scalars_of(preset, progress: float, box, spec, roi, levels) -> dict:
    """一帧的 `SnowParams`：字段和 TS 类型一一对应，前端只做运行时缩放覆盖。"""
    glow = preset.params["text"]["glow"]
    width = max(box[2] - box[0], 1)
    return {
        "canvas": [spec.canvas_w, spec.canvas_h],
        "roi": [int(value) for value in roi],
        "box": [int(value) for value in box],
        "rgbSeparation": _separation_of(preset, progress, width),
        "blur": _blur_of(preset, progress, spec.canvas_w),
        "glow": {
            "gamma": float(glow["gamma"]),
            "rtScale": float(glow["rt_scale"]),
            "levels": levels,
            "outer": _glow_layer_of(preset, "outer", progress),
            "inner": _glow_layer_of(preset, "inner", progress),
        },
        "sweep": _sweep_of(preset, progress),
    }


def _material_levels(preset) -> list[dict]:
    """7 级辉光金字塔的 taps；整行所有帧共用一份。"""
    levels = []
    for level in preset.params["text"]["glow"]["levels"]:
        samples = int(level["samples"])
        weights = [se._norm_pdf(pos / samples * 16.0, 4.0)
                   for pos in range(1, samples + 1)]
        center, taps = _taps_of(weights, float(level["down_sample"]) * se.GLOW_RT_SCALE)
        levels.append({"center": center, "taps": taps})
    return levels


def _blur_of(preset, progress: float, canvas_width: int) -> dict:
    cfg = preset.params["text"]["blur"]
    strength = se._strength(preset, progress)
    step_px = float(cfg["steps"]) * canvas_width / float(cfg["ref_width"])
    count = int(max(strength, 0.0))
    weights = [se._norm_pdf(index / strength * 13.0, 4.0)
               for index in range(1, count + 1)]
    center, taps = _taps_of(weights, step_px)
    return {"center": center, "taps": taps}


def _taps_of(weights: list[float], step_px: float) -> tuple[float, list]:
    """把「位移高斯」折成 (center, [[shift, weight]])；和 `gl_fixtures._taps` 同公式。"""
    center = se._norm_pdf(0.0, 4.0)
    total = center + 2.0 * float(sum(weights))
    merged: dict[int, float] = {}
    for index, weight in enumerate(weights):
        shift = int(round((index + 1) * step_px))
        if shift > 0:
            merged[shift] = merged.get(shift, 0.0) + float(weight) / total
    return center / total, [[shift, weight] for shift, weight in sorted(merged.items())]


def _separation_of(preset, progress: float, box_width: int) -> dict:
    cfg = preset.params["text"]["rgb_separation"]
    amount = se.curve(preset, cfg["curve"], progress) * float(cfg["scale"])
    offset = 0.1 * amount * box_width
    return {"shiftRed": int(round(offset)), "shiftBlue": int(round(-offset))}


def _glow_layer_of(preset, layer: str, progress: float) -> dict:
    intensity = se._glow_intensity(preset, layer, progress)
    factor = max(intensity * 0.5, 0.0) ** (1.0 / GLOW_GAMMA)
    tint = [float(value) for value in preset.params["text"]["glow"][layer]["tint"]]
    return {"factor": factor, "tint": tint}


def _sweep_of(preset, progress: float) -> dict:
    cfg = preset.params["text"]["sweep"]
    return {"offset": float(se.curve(preset, cfg["curve"], progress)),
            "scaleStart": float(cfg["scale_start"])}


def _layers_of(payload: dict) -> EffectTextLayers:
    """GL 材质段不需要粒子素材，只借文字层栅格器。"""
    renderer = EffectTextRenderer(payload.get("fonts_dir") or None,
                                  ffmpeg=payload.get("ffmpeg") or None)
    return EffectTextLayers(renderer)


def _spec_of(payload: dict) -> RowEffectSpec:
    progress = payload.get("preview_progress") or None
    return RowEffectSpec(
        id=payload["id"], effect_id=payload["effect_id"], text=payload["text"],
        start_frame=payload["start_frame"], end_frame=payload["end_frame"],
        anim_frames=payload["anim_frames"], canvas_w=payload["canvas_w"],
        canvas_h=payload["canvas_h"], style=SubtitleStyle(**payload["style"]),
        x=payload["x"], y=payload["y"], ink_height=payload["ink_height"],
        highlight=tuple(payload.get("highlight") or ()),
        preview_progress=tuple(progress) if progress else None)


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
