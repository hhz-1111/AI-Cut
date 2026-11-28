"""动画花字的 GL 预览材料子进程：`python huazi_gl_worker.py <payload.json>`。

为什么另起进程：花字栅格要跑 ffmpeg（字体距离场）+ 写逐字小图，和在服务进程线程里
干这个会抢 GIL（花字烘焙本来就是后台线程，可接受；这里统一照 `huazi_gl_material` 模板走
子进程，父进程只查缓存）。

产物（`manifest.json` 最后写 = 就绪）：
  motions.json  每帧「按绘制顺序平铺的 quad 列表」+ 字图清单（前端只负责画四边形）
  manifest.json canvas/left/top/frame_count/key（父进程据此拼 gl 块）

⚠️ 只读复用生产几何，**不改 huazi/***。如果下面这些私有方法语义变了，这里必须同步
（`tests/test_api_preview_huazi_gl.py` 有一条「worker 算的 region 与真实烘焙 region.json
一致」的对拍，漂了会红）：
  · `huazi_chars.HuaziCharFactory._geometry_of`（huazi_chars.py:77）——只有
    width_scale≠1 或 letter_spacing≠0 时才需要（给 `laid_out_rect` 的行中心）；
  · `huazi_bake._is_group` / `_center_of` / `_region_of` / `_clip_to_canvas` /
    `_scale_around`（huazi_bake.py:197/223/246/213/232）——整句判定、行中心、裁切区域；
    区域必须和烘焙帧的 region 完全一致，否则 GL 帧和 baked 帧尺寸对不上。
"""

import json
import shutil
import sys
from pathlib import Path

REPO_APPS = Path(__file__).resolve().parents[3]
if str(REPO_APPS) not in sys.path:
    sys.path.insert(0, str(REPO_APPS))

from server.domain.render.huazi_animation import motion_at, motions  # noqa: E402
from server.domain.render.overlay_models import HuaziOverlaySpec  # noqa: E402
from server.domain.subtitle import load_catalog, load_huazi_catalog  # noqa: E402
from server.infra.render.huazi import HuaziOverlayFactory  # noqa: E402
from server.infra.render.huazi_bake import (  # noqa: E402
    _center_of, _clip_to_canvas, _is_group, _region_of, _scale_around,
)
from server.infra.render.huazi_chars import (  # noqa: E402
    HuaziCharFactory, laid_out_rect, layout_params,
)
from server.infra.render.huazi_gl_material import MATERIAL_REVISION  # noqa: E402


def main(payload_path: str) -> int:
    payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    folder = Path(payload["cache_dir"]) / "gl" / payload["key"]
    shutil.rmtree(folder, ignore_errors=True)
    try:
        manifest, motions_data = _generate(payload)
    except Exception as exc:  # noqa: BLE001 —— 任何失败都让父进程标记 failed、回退 2D
        shutil.rmtree(folder, ignore_errors=True)
        print(f"花字 GL 材料生成失败：{exc}", file=sys.stderr)
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    _write_json(folder / "motions.json", motions_data)
    _write_json(folder / "manifest.json", manifest)
    return 0


def _generate(payload: dict) -> tuple[dict, dict]:
    factory = _factory_of(payload)
    chars = HuaziCharFactory(factory)
    overlay = HuaziOverlaySpec(**payload["overlay"])
    preset = _preset_of(payload)
    pairs, group, center = _pairs_of(chars, overlay, preset)
    dims = {path: _dims_of(path) for sprite, _, _ in pairs for path in sprite.layers}
    frames = int(overlay.animation_frames)
    left, top, width, height = _region_of_pairs(pairs, frames, group, center, overlay)
    quads = _frames_of(pairs, group, center, overlay, dims, left, top)
    manifest = {"revision": MATERIAL_REVISION, "key": payload["key"],
                "canvas": [width, height], "left": left, "top": top,
                "frame_count": len(quads)}
    motions_data = {"revision": MATERIAL_REVISION,
                    "sprites": _sprites_manifest(pairs, dims),
                    "frames": quads}
    return manifest, motions_data


def _factory_of(payload: dict) -> HuaziOverlayFactory:
    catalog = load_huazi_catalog(payload.get("huazi_styles_file") or "")
    root = Path(payload["cache_dir"])
    return HuaziOverlayFactory(
        catalog, payload.get("fonts_dir") or root, root,
        ffmpeg=payload.get("ffmpeg") or None,
        texture_root=payload.get("texture_root") or None)


def _preset_of(payload: dict):
    catalog = load_catalog(payload.get("text_animations_file") or "")
    preset_id = str(payload["overlay"].get("animation_preset") or "")
    if not preset_id:
        raise ValueError("这行没有动画预设")
    return catalog.get(preset_id)


def _pairs_of(chars: HuaziCharFactory, overlay, preset):
    """(sprite, 每帧变换采样, 落点矩形) 三元组；和 `HuaziBaker.bake` 同一套。"""
    sprites = chars.sprites(overlay)
    if not sprites:
        raise ValueError("字图栅格失败（字体/贴图/ffmpeg 不可用？）")
    plans = motions(preset, overlay.text, int(overlay.animation_frames),
                    overlay.ink_height)
    params = _layout_params(chars, overlay)
    count = len(overlay.text)
    pairs = []
    for index, sprite in enumerate(sprites):
        if sprite is None:
            continue
        rect = laid_out_rect(sprite.rect, index, count, params)
        pairs.append((sprite, plans[index], rect))
    if not pairs:
        raise ValueError("这一行没有可画的字")
    group = _is_group(preset)
    center = _center_of(pairs) if group else (0.0, 0.0)
    return pairs, group, center


def _layout_params(chars: HuaziCharFactory, overlay):
    """行样式 ScaleX / 字距的换算；都为默认值时不需要行框（center_x 会被消掉）。"""
    width_scale = float(getattr(overlay, "width_scale", 1.0) or 1.0)
    spacing = float(getattr(overlay, "letter_spacing", 0.0) or 0.0)
    if width_scale == 1.0 and spacing == 0.0:
        return (0.0, 1.0, 0.0)
    factory = chars.factory
    style = factory.style_of(overlay)
    font_file = factory.font_file_of(overlay.font or (style.font if style else ""))
    geometry = chars._geometry_of(overlay, font_file)   # 私有只读，见文件头
    if geometry is None:
        raise ValueError("花字行框算不出来")
    return layout_params(overlay, geometry[1])


def _region_of_pairs(pairs, frames: int, group: bool, center, overlay):
    region = _region_of(pairs, frames, group=group, group_center=center)
    left, top, width, height = _clip_to_canvas(region, overlay.canvas_w,
                                               overlay.canvas_h)
    if width <= 0 or height <= 0:
        raise ValueError("花字动画区域为空")
    return left, top, width, height


def _sprites_manifest(pairs, dims) -> list[dict]:
    sprites = []
    for sprite, _, _ in pairs:
        layers = [{"name": path.name, "w": dims[path][0], "h": dims[path][1]}
                  for path in sprite.layers]
        sprites.append({"char": sprite.char, "layers": layers})
    return sprites


def _frames_of(pairs, group: bool, center, overlay, dims, left: int,
               top: int) -> list[dict]:
    """每帧的 quad 列表：顺序和 `_composite` 完全一致（层号外层、字序内层）。

    只生成前 `frames-1` 帧：CPU 烘焙的**最后一帧和定格图**用的是整行栅格图裁切
    （`huazi_bake` 为了"加不加动画定下来长得一样"），那不是逐字合成能复现的；
    这一段照旧由 2D 层画定格图，GL 只负责前面的动画帧。
    """
    width_scale = float(getattr(overlay, "width_scale", 1.0) or 1.0)
    layer_count = max(len(sprite.layers) for sprite, _, _ in pairs)
    result = []
    for frame in range(max(int(overlay.animation_frames) - 1, 0)):
        quads = []
        for layer_index in range(layer_count):
            for pair_index, (sprite, samples, rect) in enumerate(pairs):
                layer = (sprite.layers[layer_index]
                         if layer_index < len(sprite.layers) else sprite.layers[0])
                motion = motion_at(samples, frame)
                quads.append(_quad_of(pair_index, layer_index, layer, rect,
                                      motion, dims, group, center, left, top,
                                      width_scale))
        result.append({"quads": quads})
    return result


def _quad_of(pair_index: int, layer_index: int, layer: Path, rect, motion, dims,
             group: bool, center, left: int, top: int,
             width_scale: float) -> dict:
    """一个字的变换：CPU `_transformed` 的 resize 尺寸 + `_sprite_origin` 的落点。"""
    src_width, src_height = dims[layer]
    scale_x = motion.scale * width_scale
    if abs(scale_x - 1.0) > 1e-6 or motion.scale != 1.0:
        width = max(1, int(round(src_width * scale_x)))
        height = max(1, int(round(src_height * motion.scale)))
    else:
        width, height = src_width, src_height
    cx = rect[0] + rect[2] / 2.0
    cy = rect[1] + rect[3] / 2.0
    if group:
        cx, cy = _scale_around(center, (cx, cy), motion.scale, motion.rotate)
    cx += motion.dx
    cy += motion.dy
    return {"s": pair_index, "l": layer_index,
            "x": int(round(cx - width / 2.0 - left)),
            "y": int(round(cy - height / 2.0 - top)),
            "w": width, "h": height,
            "rotate": round(float(motion.rotate), 4),
            "alpha": round(float(motion.alpha), 4)}


def _dims_of(path: Path) -> tuple[int, int]:
    import cv2
    import numpy as np

    try:
        buffer = np.fromfile(str(path), dtype=np.uint8)
    except OSError as exc:
        raise ValueError(f"字图读不出来：{path.name}") from exc
    image = cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3 or image.shape[2] != 4:
        raise ValueError(f"字图不是 RGBA：{path.name}")
    return int(image.shape[1]), int(image.shape[0])


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
