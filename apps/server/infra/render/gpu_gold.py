"""gold 的单层 deep_glow GPU 版。

CPU 顺序（`gold_effect.deep_glow`）：
  50% 降采样 → 7 级链式 gamma2.2 X/Y 模糊 → 每级回全尺寸
  → factor 后 screen stack → 乘 tint → 与 source 屏合。

链本身全程在半分辨率小图上走（每级只是回全尺寸给 stack 用），跟 CPU 一致；
`_gamma_block` / `_resample_block` / 空权重处理不能复用 snow 的（见各自 docstring）。
"""

import tempfile
from pathlib import Path

import numpy as np

from . import gold_effect as ge
from .gpu_rgba import alpha_plane, combine_premultiplied
from .gpu_snow import _blur_block, _output_block

GAMMA = 2.2


def deep_glow_hook(preset, radius: float, intensity: float, tint,
                   canvas_w: int, canvas_h: int, gamma: float = GAMMA,
                   blend: bool = True,
                   roi_px: tuple[int, int] | None = None) -> str:
    """输入是预乘 RGB 不透明图；输出单层 deep_glow 的 RGB。

    alpha 通道传 gamma=1（CPU 里 alpha 是线性模糊）。
    blend=False 时只输出 GLOW，最后与 source 的屏合由 CPU 做。
    `roi_px` 是输入图的实际尺寸（画布裁出来的 ROI）；不传就按整画布算。
    """
    if radius <= 0.0 or intensity <= 0.0:
        return _identity_hook()
    roi_w, roi_h = roi_px or (canvas_w, canvas_h)
    small_w = int(roi_w * ge.GLOW_RT_SCALE)
    small_h = int(roi_h * ge.GLOW_RT_SCALE)
    levels = ge.glow_levels(preset, radius, canvas_w, canvas_h)
    blocks = [_resample_block("HOOKED", "SMALL", small_w, small_h,
                              roi_w / small_w, roi_h / small_h)]
    names, current = [], "SMALL"
    for index, level in enumerate(levels):
        if level["weights"]:
            current = _blur_chain(blocks, index, current, level,
                                  (canvas_w, canvas_h), (roi_w, roi_h),
                                  (small_w, small_h), gamma)
        blocks.append(_resample_block(current, f"LF{index}", roi_w, roi_h,
                                      small_w / roi_w, small_h / roi_h))
        names.append(f"LF{index}")
    factor = max(intensity * 0.5, 0.0) ** (1.0 / GAMMA)
    blocks.append(_stack_tinted(names, "GLOW", factor, tint))
    blocks.append(_blend_hook() if blend else _output_block("GLOW"))
    return "\n\n".join(blocks)


def _blur_chain(blocks: list[str], index: int, source: str, level: dict,
                canvas: tuple[int, int], roi: tuple[int, int],
                small: tuple[int, int], gamma: float) -> str:
    """一级 gamma 空间 X/Y 模糊，返回这一级在小图上的名字。

    CPU `gaussian_axis` 在 `weights` 为空时是恒等（没有 shift，只乘 center/total=1）。
    以前这里补一个 `[1.0]` 权重，GPU 就会凭空多一次 1~3px 的 3 抽头模糊，
    半径 <128 的前几级（inner 全帧都在这区间）整个偏宽，所以空权重直接不生成 pass。
    """
    blocks.append(_gamma_block(source, f"G{index}A", gamma))
    blocks.append(_blur_block(f"G{index}A", f"G{index}X", 0, level["weights"],
                              _step_px(level["dx"], canvas[0], roi[0], small[0])))
    blocks.append(_blur_block(f"G{index}X", f"G{index}Y", 1, level["weights"],
                              _step_px(level["dy"], canvas[1], roi[1], small[1])))
    blocks.append(_gamma_block(f"G{index}Y", f"G{index}L", 1.0 / gamma))
    return f"G{index}L"


def _gamma_block(source: str, target: str, power: float) -> str:
    """gamma 幂 pass，两边都夹 0（必须保零）。

    CPU `_blur_gamma` 是正幂夹 1e-6、反幂夹 **0**；`gpu_snow._pow_block` 反幂也夹
    1e-6，`pow(1e-6, 1/2.2)=0.48/255` 的底噪被 7 级 screen 叠成整帧 4/255 的雾。
    """
    body = (f"vec4 hook() {{ vec4 c = {source}_tex({source}_pos); "
            f"return vec4(pow(clamp(c.rgb, 0.0, 1.0), vec3({power:.8f})), 1.0); }}")
    return (f"//!HOOK MAIN\n//!BIND {source}\n//!SAVE {target}\n"
            f"//!WIDTH {source}.w\n//!HEIGHT {source}.h\n{body}")


def _resample_block(source: str, target: str, out_w: int, out_h: int,
                    cover_x: float, cover_y: float) -> str:
    """面积重采样（对齐 CPU `resize` 的 INTER_AREA）；cover 是一个输出像素覆盖几个源像素。

    尺寸必须写成算好的整数：libplacebo 会把 `HOOKED.w 0.5 *` 自己取整，ROI 宽 1289
    时小图要么 644 要么 645，和 CPU 的 `int(ROI*0.5)` 对不上，整条链就错半像素
    （实测字边差到 53/255）。
    """
    body = f"""vec4 fetch(ivec2 p) {{
  p = clamp(p, ivec2(0), ivec2({source}_size) - 1);
  return {source}_mul * texelFetch({source}_raw, p, 0);
}}
vec4 hook() {{
  vec2 p = {source}_pos * {source}_size;
  vec2 half_size = vec2({0.5 * cover_x:.8f}, {0.5 * cover_y:.8f});
  vec2 a = p - half_size;
  vec2 b = p + half_size;
  vec4 acc = vec4(0.0);
  float area = 0.0;
  for (int y = int(floor(a.y)); y < int(ceil(b.y)); y++) {{
    float wy = min(b.y, float(y + 1)) - max(a.y, float(y));
    for (int x = int(floor(a.x)); x < int(ceil(b.x)); x++) {{
      float wx = min(b.x, float(x + 1)) - max(a.x, float(x));
      float w = wx * wy;
      acc += fetch(ivec2(x, y)) * w;
      area += w;
    }}
  }}
  return vec4(acc.rgb / max(area, 0.000001), 1.0);
}}"""
    return (f"//!HOOK MAIN\n//!BIND {source}\n//!SAVE {target}\n"
            f"//!WIDTH {out_w}\n//!HEIGHT {out_h}\n{body}")


def _step_px(dx: float, canvas: int, roi: int, small: int) -> float:
    """小图上的像素步长，和 CPU `gold_effect._span_fix` 同式。

    不是 `dx*画布*0.5`：ROI 是奇数时 CPU 的小图宽是 `int(ROI*0.5)`，两者差 0.08%，
    正好够让 `int(round((k+1)*step))` 取到相邻的步长，卷积核就跟 CPU 不是同一个了
    （实测 f40 inner 第 5 级抽头 CPU 1,1,2 / GPU 1,2,2，字框内差 39/255）。
    """
    return dx * (canvas / float(roi)) * small


def _stack_tinted(names: list[str], target: str, factor: float, tint) -> str:
    binds = "\n".join(f"//!BIND {name}" for name in names)
    expr = " * ".join(
        f"(vec4(1.0) - clamp({name}_tex({name}_pos) * {factor:.8f}, 0.0, 1.0))"
        for name in names)
    body = (f"vec4 hook() {{ vec4 r = vec4(1.0) - {expr}; "
            f"vec3 c = clamp(r.rgb * {max(factor, 1.0):.8f}, 0.0, 1.0); "
            f"return vec4(c * vec3({tint[0]:.6f}, {tint[1]:.6f}, {tint[2]:.6f}), 1.0); }}")
    return (f"//!HOOK MAIN\n{binds}\n//!SAVE {target}\n"
            f"//!WIDTH {names[0]}.w\n//!HEIGHT {names[0]}.h\n{body}")


def _blend_hook() -> str:
    return """//!HOOK MAIN
//!BIND HOOKED
//!BIND GLOW
vec4 hook() {
  vec3 glow = GLOW_tex(GLOW_pos).rgb;
  vec3 src = HOOKED_tex(HOOKED_pos).rgb;
  return vec4(vec3(1.0) - (vec3(1.0) - glow) * (vec3(1.0) - src), 1.0);
}"""


def render_frame(preset, assets, text_rgba: np.ndarray, progress: float,
                 root) -> np.ndarray:
    """一帧 gold 的 GPU 合成（粒子仍 CPU）；返回直通 RGBA。"""
    box = ge.effect_box(text_rgba)
    if box is None:
        return np.zeros_like(text_rgba)
    canvas_h, canvas_w = text_rgba.shape[:2]
    margin = ge.glow_margin(preset)
    roi = ge.expand_box(box, margin, canvas_w, canvas_h)
    text = ge.premultiply(text_rgba[roi[1]:roi[3], roi[0]:roi[2]])
    local_box = (box[0] - roi[0], box[1] - roi[1],
                 box[2] - roi[0], box[3] - roi[1])
    noise, sweep = ge.masks(preset, assets, local_box,
                            roi[2] - roi[0], roi[3] - roi[1], progress)
    text_rt = text * noise[:, :, None]
    clear_rt = text * sweep[:, :, None]
    inner = _layer(preset, text_rt, "inner", progress, canvas_w, canvas_h, root)
    outer = _layer(preset, clear_rt, "outer", progress, canvas_w, canvas_h, root)
    layer = ge.over(inner, outer)
    canvas = np.zeros((canvas_h, canvas_w, 4), np.float32)
    canvas[roi[1]:roi[3], roi[0]:roi[2]] = layer
    dust = ge.particles(preset, assets, box, canvas_w, canvas_h, progress)
    return ge.to_straight_keep_light(ge.screen_rgb(canvas, dust))


def _layer(preset, source, name, progress, canvas_w, canvas_h, root) -> np.ndarray:
    radius = ge._radius(preset, name, progress)
    intensity = ge._intensity(preset, name, progress)
    # 没有辉光时 CPU deep_glow 直接返回源图。以前这里照样跑 shader（返回源图）再屏合一次，
    # 等于把光算了两遍：动画结束的定格帧（progress=1.0）会亮 13.8%，而这一帧后面整行都在重复。
    if radius <= 0.0 or intensity <= 0.0:
        return source
    tint = preset.params["glow"][name]["tint"]
    rgb_glow = _run(source[:, :, :3], preset, radius, intensity, tint,
                    canvas_w, canvas_h, root, name + "_rgb", gamma=GAMMA,
                    blend=False)
    alpha_in = alpha_plane(source)
    alpha_glow = _run(alpha_in, preset, radius, intensity, [1.0, 1.0, 1.0],
                      canvas_w, canvas_h, root, name + "_a", gamma=1.0,
                      blend=False)
    rgb = 1.0 - (1.0 - rgb_glow[:, :, :3]) * (1.0 - source[:, :, :3])
    alpha = 1.0 - (1.0 - alpha_glow[:, :, :1]) * (1.0 - alpha_in[:, :, :1])
    return combine_premultiplied(rgb, alpha, clamp=False)


def _run(rgb, preset, radius, intensity, tint, canvas_w, canvas_h, root,
         tag, gamma, blend) -> np.ndarray:
    from .gpu_rgba import read_rgba_png, write_rgba_png
    from .gpu_shader import run_png_shader
    opaque = np.ones_like(rgb)
    opaque[:, :, :3] = rgb
    src = root / f"{tag}_in.png"
    dst = root / f"{tag}_out.png"
    write_rgba_png(src, opaque)
    run_png_shader(src, dst, deep_glow_hook(
        preset, radius, intensity, tint, canvas_w, canvas_h, gamma=gamma,
        blend=blend, roi_px=(rgb.shape[1], rgb.shape[0])))
    out = read_rgba_png(dst)
    if out is None:
        raise RuntimeError("gold GPU：deep_glow shader 失败")
    return out


from .gpu import current as gpu_current


class GpuGoldRenderer:
    """gold 的 GPU 帧来源；粒子仍 CPU。"""

    name = "gpu-libplacebo-gold"

    def __init__(self, text_layers, assets) -> None:
        self.text_layers = text_layers
        self.assets = assets

    def frames(self, preset, spec):
        if spec.effect_id != "gold":
            return None
        progress_list = spec.preview_progress
        total = len(progress_list) if progress_list else spec.anim_frames + 1
        text = self.text_layers.gold_text(spec)
        if text is None:
            return None
        with tempfile.TemporaryDirectory(prefix="cut-gpu-gold-") as folder:
            root = Path(folder)
            for frame in range(total):
                progress = (progress_list[frame] if progress_list
                            else frame / float(spec.anim_frames)
                            if spec.anim_frames else 1.0)
                try:
                    yield render_frame(preset, self.assets, text, progress, root)
                except (RuntimeError, OSError):
                    return


class AutoEffectRenderer:
    """snow/gold 走 GPU，其余/不可用/失败回 CPU。默认不启用。

    gold 只接**整段批处理**（`gpu_gold_batch`）：一帧不产就直接回 CPU，
    **不回退**到逐帧 gold GPU —— 那条路比 CPU 慢 15 倍，只留作调试。
    """

    name = "auto-gpu-cpu"

    def __init__(self, cpu, gpu_snow=None, gpu_gold=None, gpu_gold_batch=None) -> None:
        self.cpu = cpu
        self.gpu_snow = gpu_snow
        #: 逐帧 gold GPU：只留作调试/兼容，frames 里**不路由**到它
        self.gpu_gold = gpu_gold
        self.gpu_gold_batch = gpu_gold_batch

    def frames(self, preset, spec):
        if spec.effect_id == "snow" and self.gpu_snow is not None and gpu_current().available:
            produced = False
            for frame in self.gpu_snow.frames(preset, spec):
                produced = True
                yield frame
            if produced:
                return
        if spec.effect_id == "gold" and self.gpu_gold_batch is not None:
            produced = False
            for frame in self.gpu_gold_batch.frames(preset, spec):
                produced = True
                yield frame
            if produced:
                return
            # 一帧不产（GPU 不可用/shader 失败/素材缺失）→ CPU；不回退逐帧 GPU
            yield from self.cpu.frames(preset, spec)
            return
        yield from self.cpu.frames(preset, spec)


def _identity_hook() -> str:
    return """//!HOOK MAIN
//!BIND HOOKED
vec4 hook() { return HOOKED_tex(HOOKED_pos); }"""
