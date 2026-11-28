"""gold 整段批处理的 libplacebo shader：4 条链竖堆进一张图。

为什么两条链要挤进一个 shader（而不是一个进程里放 4 个 filter 实例）：固定开销
（Vulkan 设备初始化 ≈0.9s）是按 **libplacebo 实例**算的，不是按进程算的；4 个实例
就是 4 份开销（docs/GPU_GOLD_1080P_BENCH.md）。

输入一张图 = 4 个 ROI block 竖堆 + 末行 metadata：
  块 0/2 = inner 的 RGB/alpha，块 1/3 = outer 的 RGB/alpha（0/1 走 gamma 2.2，2/3 线性）；
  末行 8 个像素 = inner/outer 的 radius/intensity（各存 float32 原始字节）。
radius 一变，7 级模糊的抽头数/步长/权重全变，所以这些按 metadata 里的 radius 在
shader 里现算，公式和 CPU `gold_effect.glow_levels` 逐项一致。
"""

from typing import NamedTuple

from . import gold_effect as ge
from .gpu_gold import GAMMA

BLOCKS = 4
LEVELS = 7
#: 每级「降采样倍数」和「单边抽头数」的 GLSL 表达式；radius 是运行时变量。
_DOWNS = ("1.0", "1.0", "d2", "d3", "d4", "d5", "d6")
_COUNTS = ("radius / 16.0 * 0.125", "radius / 16.0 * 0.25", "radius / 16.0 / d2 * 0.5",
           "radius / 16.0 / d3", "radius / d4 * 0.125", "radius / d5 * 0.25",
           "radius / d6 * 0.5")


class BatchLayout(NamedTuple):
    """批处理 shader 的几何/精度参数；renderer 按整行算一次，shader 只读。"""

    roi_w: int
    roi_h: int
    small_w: int
    small_h: int
    input_h: int
    max_taps: tuple[int, ...]
    step_x: float
    step_y: float


def layout_of(preset, canvas_w: int, canvas_h: int, roi_w: int, roi_h: int,
              params) -> BatchLayout:
    """整行的抽头上限/模糊步长；shader 是编译期代码，这些必须先算死。"""
    taps = [0] * LEVELS
    for values in params:
        for radius in (values[0], values[2]):
            levels = ge.glow_levels(preset, radius, canvas_w, canvas_h)
            for level, item in enumerate(levels):
                taps[level] = max(taps[level], len(item["weights"]))
    base = max(min(canvas_w, canvas_h), max(canvas_w, canvas_h) / 2.0)
    normal = float(preset.params["glow"]["normalization_size"])
    small_w = int(roi_w * ge.GLOW_RT_SCALE)
    small_h = int(roi_h * ge.GLOW_RT_SCALE)
    return BatchLayout(
        roi_w=roi_w, roi_h=roi_h, small_w=small_w, small_h=small_h,
        input_h=BLOCKS * roi_h + 1, max_taps=tuple(taps),
        step_x=base / normal * small_w / float(roi_w),
        step_y=base / normal * small_h / float(roi_h))


def batch_material_hook(preset, layout: BatchLayout) -> str:
    """整段 deep_glow 的 shader：一条跑完整行，逐帧参数在末行 metadata。"""
    blocks = [_area_resample(layout, "HOOKED", "SMALL", layout.small_w,
                             BLOCKS * layout.small_h, layout.roi_w, layout.roi_h)]
    source = "SMALL"
    for level in range(LEVELS):
        forward, inverse = f"G{level}A", f"G{level}L"
        blocks.append(_batch_gamma(layout, source, forward, forward_power=True))
        blocks.append(_batch_blur(preset, layout, level, forward, f"G{level}X", axis=0))
        blocks.append(_batch_blur(preset, layout, level, f"G{level}X", f"G{level}Y", axis=1))
        blocks.append(_batch_gamma(layout, f"G{level}Y", inverse, forward_power=False))
        blocks.append(_area_resample(layout, inverse, f"LF{level}", layout.roi_w,
                                     BLOCKS * layout.roi_h, layout.small_w, layout.small_h))
        source = inverse
    blocks.append(_batch_stack(preset, layout))
    return "\n\n".join(blocks) + "\n"


def _decode_glsl() -> str:
    """metadata 值按 float32 原始字节读回；量化过的 radius 会把抽头翻到相邻档。"""
    return """float _decode(vec4 a, vec4 b) {
  uint bits = uint(round(a.r * 255.0)) | (uint(round(a.g * 255.0)) << 8)
      | (uint(round(a.b * 255.0)) << 16) | (uint(round(b.r * 255.0)) << 24);
  return uintBitsToFloat(bits);
}"""


def _area_resample(layout: BatchLayout, source: str, target: str, out_w: int,
                   out_h: int, block_w: int, block_h: int) -> str:
    """面积重采样（对齐 CPU `resize` 的 INTER_AREA）；fetch 夹在各自 block 内。

    4 个 block 竖堆成一张图的代价：不当心夹边的话，block 边界的重采样会串到隔壁块。
    """
    cover_x, cover_y = block_w / float(out_w), block_h * BLOCKS / float(out_h)
    body = f"""vec4 _fetch(ivec2 p, int blk) {{
  p.x = clamp(p.x, 0, {block_w - 1});
  p.y = clamp(p.y, blk * {block_h}, blk * {block_h} + {block_h - 1});
  return {source}_mul * texelFetch({source}_raw, p, 0);
}}
vec4 hook() {{
  vec2 o = {source}_pos * vec2({out_w}.0, {out_h}.0);
  int blk = min(int(floor(o.y / {out_h // BLOCKS}.0)), {BLOCKS - 1});
  vec2 p = o * vec2({cover_x:.9f}, {cover_y:.9f});
  vec2 a = p - vec2({0.5 * cover_x:.9f}, {0.5 * cover_y:.9f});
  vec2 b = p + vec2({0.5 * cover_x:.9f}, {0.5 * cover_y:.9f});
  vec4 acc = vec4(0.0);
  float area = 0.0;
  for (int y = int(floor(a.y)); y < int(ceil(b.y)); y++) {{
    float wy = min(b.y, float(y + 1)) - max(a.y, float(y));
    for (int x = int(floor(a.x)); x < int(ceil(b.x)); x++) {{
      float w = (min(b.x, float(x + 1)) - max(a.x, float(x))) * wy;
      acc += _fetch(ivec2(x, y), blk) * w;
      area += w;
    }}
  }}
  return vec4(acc.rgb / max(area, 0.000001), 1.0);
}}"""
    return (f"//!HOOK MAIN\n//!BIND {source}\n//!SAVE {target}\n"
            f"//!WIDTH {out_w}\n//!HEIGHT {out_h}\n{body}")


def _batch_gamma(layout: BatchLayout, source: str, target: str,
                 forward_power: bool) -> str:
    """gamma 幂 pass：RGB 两条链 2.2，alpha 两条链线性（块号决定，同一个 pass 里分支）。"""
    power = GAMMA if forward_power else 1.0 / GAMMA
    body = f"""vec4 hook() {{
  vec2 o = {source}_pos * vec2({layout.small_w}.0, {BLOCKS * layout.small_h}.0);
  int blk = min(int(floor(o.y / {layout.small_h}.0)), {BLOCKS - 1});
  float g = (blk < 2) ? {power:.8f} : 1.0;
  vec4 c = {source}_tex({source}_pos);
  return vec4(pow(clamp(c.rgb, 0.0, 1.0), vec3(g)), 1.0);
}}"""
    return (f"//!HOOK MAIN\n//!BIND {source}\n//!SAVE {target}\n"
            f"//!WIDTH {layout.small_w}\n//!HEIGHT {BLOCKS * layout.small_h}\n{body}")


def _blur_sampling_glsl(layout: BatchLayout, source: str) -> str:
    """模糊 pass 的取数辅助：位置按 block 夹边，竖堆的 4 块才不会互相串。"""
    return f"""vec4 _fetch(vec2 off, int blk) {{
  ivec2 p = ivec2(floor({source}_pos * vec2({layout.small_w}.0, {BLOCKS * layout.small_h}.0) + off));
  p.x = clamp(p.x, 0, {layout.small_w - 1});
  p.y = clamp(p.y, blk * {layout.small_h}, blk * {layout.small_h} + {layout.small_h - 1});
  return {source}_mul * texelFetch({source}_raw, p, 0);
}}"""


def _blur_kernel_glsl(layout: BatchLayout, source: str, level: int, axis: int,
                      over: float, taps: int) -> str:
    """一级模糊的抽头表：count/步长/权重全按 metadata 的 radius 现算（CPU 同公式）。

    空权重的抽头只进归一化分母、不做累加 —— 和逐帧 shader 一致，别顺手改。
    """
    step = layout.step_x if axis == 0 else layout.step_y
    return f"""  vec2 o = {source}_pos * vec2({layout.small_w}.0, {BLOCKS * layout.small_h}.0);
  int blk = min(int(floor(o.y / {layout.small_h}.0)), {BLOCKS - 1});
  int slot = (blk == 1 || blk == 3) ? 1 : 0;
  float radius = _decode(HOOKED_mul * texelFetch(HOOKED_raw, ivec2(4 * slot, {layout.input_h - 1}), 0),
                         HOOKED_mul * texelFetch(HOOKED_raw, ivec2(4 * slot + 1, {layout.input_h - 1}), 0));
  float d2 = min(max(radius / 128.0, 1.0), 2.0);
  float d3 = min(max(radius / 64.0, 1.0), 4.0);
  float d4 = max(radius / 32.0, 1.0);
  float d5 = max(radius / 16.0, 1.0);
  float d6 = max(radius / 8.0, 1.0);
  float count = {_COUNTS[level]};
  float n = floor(count);
  float step_px = {_DOWNS[level]} * {step:.9f};
  float w[{taps}];
  float total = 1.0;
  for (int k = 0; k < {taps}; k++) {{
    w[k] = (float(k) < n)
        ? exp(-0.5 * pow((float(k) + 1.0) / count * {over:.8f}, 2.0)) : 0.0;
    total += 2.0 * w[k];
  }}"""


def _batch_blur(preset, layout: BatchLayout, level: int, source: str, target: str,
                axis: int) -> str:
    """一级单方向高斯：kernel 由 `_blur_kernel_glsl` 拼，这里只做累加。

    抽头位置必须用 `roundEven`：逐帧路径是 Python `round()`（四舍六入五取偶），
    `floor(x+0.5)` 会把正好 x.5 的抽头挪一格 —— 720×1280 画布下步长 0.5，
    第 0 个抽头就落在 0.5，整条辉光都偏。
    """
    over = float(preset.params["glow"]["radius_over_sigma"])
    offset = "vec2(sh, 0.0)" if axis == 0 else "vec2(0.0, sh)"
    taps = max(layout.max_taps[level], 1)
    body = f"""{_decode_glsl()}
{_blur_sampling_glsl(layout, source)}
vec4 hook() {{
{_blur_kernel_glsl(layout, source, level, axis, over, taps)}
  vec4 acc = _fetch(vec2(0.0), blk) * (1.0 / total);
  for (int k = 0; k < {taps}; k++) {{
    float sh = roundEven((float(k) + 1.0) * step_px);
    if (w[k] > 0.0 && sh > 0.5) {{
      acc += _fetch({offset}, blk) * (w[k] / total);
      acc += _fetch(-{offset}, blk) * (w[k] / total);
    }}
  }}
  return vec4(clamp(acc.rgb, 0.0, 1.0), 1.0);
}}"""
    return (f"//!HOOK MAIN\n//!BIND HOOKED\n//!BIND {source}\n//!SAVE {target}\n"
            f"//!WIDTH {layout.small_w}\n//!HEIGHT {BLOCKS * layout.small_h}\n{body}")


def _batch_stack(preset, layout: BatchLayout) -> str:
    """7 级屏合 + 乘 tint：逐帧 factor 从 metadata 的 intensity 现算。"""
    names = [f"LF{level}" for level in range(LEVELS)]
    binds = "\n".join(f"//!BIND {name}" for name in names)
    fetch = "\n".join(f"  vec4 lf{index} = {name}_mul * texelFetch({name}_raw, p, 0);"
                      for index, name in enumerate(names))
    multiply = "\n".join(f"  prod *= (vec4(1.0) - clamp(lf{index} * f, 0.0, 1.0));"
                         for index in range(LEVELS))
    inner_tint = _vec3(preset.params["glow"]["inner"]["tint"])
    outer_tint = _vec3(preset.params["glow"]["outer"]["tint"])
    body = f"""{_decode_glsl()}
vec4 hook() {{
  vec2 o = HOOKED_pos * vec2({layout.roi_w}.0, {layout.input_h}.0);
  if (o.y >= {BLOCKS * layout.roi_h}.0) {{ return vec4(0.0, 0.0, 0.0, 1.0); }}
  int blk = min(int(floor(o.y / {layout.roi_h}.0)), {BLOCKS - 1});
  ivec2 p = ivec2(floor(o));
  p.x = clamp(p.x, 0, {layout.roi_w - 1});
  p.y = clamp(p.y, blk * {layout.roi_h}, blk * {layout.roi_h} + {layout.roi_h - 1});
{fetch}
  int slot = (blk == 1 || blk == 3) ? 1 : 0;
  float intensity = _decode(HOOKED_mul * texelFetch(HOOKED_raw, ivec2(4 * slot + 2, {layout.input_h - 1}), 0),
                            HOOKED_mul * texelFetch(HOOKED_raw, ivec2(4 * slot + 3, {layout.input_h - 1}), 0));
  float f = pow(max(intensity * 0.5, 0.0), {1.0 / GAMMA:.8f});
  vec4 prod = vec4(1.0);
{multiply}
  vec3 tint = vec3(1.0);
  if (blk == 0) {{ tint = vec3({inner_tint}); }}
  if (blk == 1) {{ tint = vec3({outer_tint}); }}
  vec3 c = clamp((vec4(1.0) - prod).rgb * max(f, 1.0), 0.0, 1.0);
  return vec4(c * tint, 1.0);
}}"""
    return f"//!HOOK MAIN\n//!BIND HOOKED\n{binds}\n{body}"


def _vec3(tint) -> str:
    return ", ".join(f"{float(value):.6f}" for value in tint)
