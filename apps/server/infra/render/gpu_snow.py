"""snow 材质的 GPU 基础 pass：水平高斯（blur1）。

输入必须是**预乘 RGB 的不透明图**（alpha=255），输出同尺寸不透明 RGB。
这是完整 snow shader 的第一段；后续 glow/sweep 复用同样的输入约定。
"""

import numpy as np

from . import snow_effect as se


def glow_stack_hook(preset, canvas_width: int) -> str:
    """只生成辉光层的 screen stack（用于单层对比，不含文字/扫光/粒子）。"""
    glow = preset.params["text"]["glow"]
    rt_scale = float(glow["rt_scale"])
    gamma = float(glow["gamma"])
    blocks = [_area_block("HOOKED", "SMALL", rt_scale)]
    names = []
    for index, level in enumerate(glow["levels"]):
        samples = int(level["samples"])
        step = float(level["down_sample"]) * rt_scale
        weights = [se._norm_pdf(pos / samples * 16.0, 4.0)
                   for pos in range(1, samples + 1)]
        source = "SMALL" if index == 0 else f"L{index - 1}"
        blocks.append(_pow_block(source, f"G{index}A", gamma))
        blocks.append(_blur_block(f"G{index}A", f"G{index}X", 0, weights, step))
        blocks.append(_blur_block(f"G{index}X", f"G{index}Y", 1, weights, step))
        blocks.append(_pow_block(f"G{index}Y", f"L{index}", 1.0 / gamma))
        full = f"LF{index}"
        blocks.append(_area_block(f"L{index}", full, 1.0 / rt_scale))
        names.append(full)
    blocks.append(_stack_block(names, "GLOW"))
    blocks.append(_output_block("GLOW"))
    return "\n\n".join(blocks) + "\n"


















def material_hook(preset, progress: float, box, canvas_width: int,
                  canvas_height: int, alpha: bool = False) -> str:
    """完整 snow 材质（不含粒子/花字）：模糊 → 7 级辉光 → outer/inner → 扫光 → 文字屏合。

    RGB 走一遍；alpha 通道再走一遍（tint 固定白），最后合并成 RGBA。
    """
    glow = preset.params["text"]["glow"]
    rt_scale = float(glow["rt_scale"])
    gamma = float(glow["gamma"])
    levels = glow["levels"]
    strength = se._strength(preset, progress)
    cfg = preset.params["text"]["blur"]
    step = float(cfg["steps"]) * canvas_width / float(cfg["ref_width"])
    weights = [se._norm_pdf(index / strength * 13.0, 4.0)
               for index in range(1, int(np.floor(strength)) + 1)]
    blocks = [_area_block("HOOKED", "SMALL", rt_scale)]
    names = []
    for index, level in enumerate(levels):
        samples = int(level["samples"])
        level_step = float(level["down_sample"]) * rt_scale
        level_weights = [se._norm_pdf(pos / samples * 16.0, 4.0)
                         for pos in range(1, samples + 1)]
        source = "SMALL" if index == 0 else f"L{index - 1}"
        blocks.append(_pow_block(source, f"G{index}A", gamma))
        blocks.append(_blur_block(f"G{index}A", f"G{index}X", 0,
                                  level_weights, level_step))
        blocks.append(_blur_block(f"G{index}X", f"G{index}Y", 1,
                                  level_weights, level_step))
        blocks.append(_pow_block(f"G{index}Y", f"L{index}", 1.0 / gamma))
        full = f"LF{index}"
        blocks.append(_area_block(f"L{index}", full, 1.0 / rt_scale))
        names.append(full)
    outer = _glow_intensity(preset, "outer", progress)
    inner = _glow_intensity(preset, "inner", progress)
    white = [1.0, 1.0, 1.0]
    blocks.append(_shaded_stack(names, "OUTER", outer,
                                white if alpha else glow["outer"]["tint"]))
    blocks.append(_shaded_stack(names, "INNER", inner,
                                white if alpha else glow["inner"]["tint"]))
    blocks.append(_blend_block(box, canvas_width, canvas_height, preset,
                               progress))
    return "\n\n".join(blocks) + "\n"


def _glow_intensity(preset, layer: str, progress: float) -> float:
    params = preset.params["text"]["glow"][layer]
    curve = preset.curves[params["curve_intensity"]]
    return se._glow_intensity(preset, layer, progress)


def _shaded_stack(names: list[str], target: str, intensity: float,
                  tint) -> str:
    factor = max(intensity * 0.5, 0.0) ** (1.0 / 2.4)
    binds = "\n".join(f"//!BIND {name}" for name in names)
    expr = " * ".join(
        f"(vec4(1.0) - clamp({name}_tex({name}_pos) * {factor:.8f}, 0.0, 1.0))"
        for name in names)
    body = (f"vec4 hook() {{ vec4 r = vec4(1.0) - {expr}; "
            f"vec3 c = clamp(r.rgb * {max(factor, 1.0):.8f}, 0.0, 1.0); "
            f"return vec4(c * vec3({tint[0]:.6f}, {tint[1]:.6f}, {tint[2]:.6f}), 1.0); }}")
    return (f"//!HOOK MAIN\n{binds}\n//!SAVE {target}\n"
            f"//!WIDTH {names[0]}.w\n//!HEIGHT {names[0]}.h\n{body}")


def _blend_block(box, canvas_width: int, canvas_height: int, preset,
                 progress: float) -> str:
    x0, y0, x1, y1 = box
    width = max(x1 - x0, 1)
    height = max(y1 - y0, 1)
    sweep = preset.params["text"]["sweep"]
    offset = se.curve(preset, sweep["curve"], progress)
    aspect = width / float(height)
    scale_start = float(sweep["scale_start"])
    body = f"""//!HOOK MAIN
//!BIND HOOKED
//!BIND OUTER
//!BIND INNER
vec4 hook() {{
  vec2 p = HOOKED_pos * HOOKED_size;
  float u = (p.x - {x0}.0) / {width}.0;
  float v = (p.y - {y0}.0) / {height}.0;
  float dx = (u - {offset:.8f}) * {aspect:.8f};
  float dy = v - 0.5;
  float d = sqrt(dx * dx + dy * dy) * {scale_start:.8f};
  float mask = 1.0 - smoothstep(0.0, 1.0, d);
  vec3 outer = OUTER_tex(OUTER_pos).rgb;
  vec3 inner = INNER_tex(INNER_pos).rgb;
  vec3 glow = clamp(outer + inner * mask, 0.0, 1.0);
  vec4 text = HOOKED_tex(HOOKED_pos);
  vec3 out_color = vec3(1.0) - (vec3(1.0) - glow) * (vec3(1.0) - text.rgb);
  return vec4(out_color, 1.0);
}}"""
    return body
    """生成 snow 7 级辉光的屏幕合成（不含文字/扫光/粒子）。

    输入是预乘 RGB 不透明图；输出同画布尺寸的辉光层（alpha=1）。
    CPU 顺序：40% 降采样 → 每级 gamma 域 X/Y 高斯 → 回全尺寸 → screen stack。
    这里保留同样的顺序，只是每级在 40% RT 上做，最后一次性放大。
    """
    glow = preset.params["text"]["glow"]
    rt_scale = float(glow["rt_scale"])
    gamma = float(glow["gamma"])
    levels = glow["levels"]
    names = []
    blocks = [_copy_block("HOOKED", "SMALL", downsample=rt_scale)]
    for index, level in enumerate(levels):
        samples = int(level["samples"])
        step = float(level["down_sample"]) * rt_scale
        weights = [se._norm_pdf(pos / samples * 16.0, 4.0)
                   for pos in range(1, samples + 1)]
        src = "SMALL" if index == 0 else f"L{index - 1}"
        gamma_name = f"G{index}A"
        blocks.append(_pow_block(src, gamma_name, gamma))
        x_name = f"G{index}X"
        y_name = f"G{index}Y"
        blocks.append(_blur_block(gamma_name, x_name, 0, weights, step))
        blocks.append(_blur_block(x_name, y_name, 1, weights, step))
        out = f"L{index}"
        blocks.append(_pow_block(y_name, out, 1.0 / gamma))
        full = f"LF{index}"
        blocks.append(_area_block(out, full, 1.0 / rt_scale))
        names.append(full)
    blocks.append(_stack_block(names, "GLOW"))
    blocks.append(_output_block("GLOW"))
    # libplacebo 的 block 之间必须有空行，否则只认第一个 block（实测）。
    return "\n\n".join(blocks) + "\n"




def _area_block(source: str, target: str, scale: float) -> str:
    """按面积加权重采样；scale = 输出尺寸 / 输入尺寸。

    OpenCV `INTER_AREA` 就是面积平均；GPU 的 texture 线性采样在 40% 缩放时
    和它对不上（实测差 ~4.6/255）。这里逐像素算覆盖面积，和 CPU 对齐。
    """
    width = f"{source}.w {scale:.6f} *"
    height = f"{source}.h {scale:.6f} *"
    body = f"""vec4 fetch(ivec2 p) {{
  p = clamp(p, ivec2(0), ivec2({source}_size) - 1);
  return {source}_mul * texelFetch({source}_raw, p, 0);
}}
vec4 hook() {{
  vec2 p = {source}_pos * {source}_size;
  float half_size = 0.5 / {scale:.8f};
  vec2 a = p - vec2(half_size);
  vec2 b = p + vec2(half_size);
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
            f"//!WIDTH {width}\n//!HEIGHT {height}\n{body}")


def _pow_block(source: str, target: str, power: float) -> str:
    body = (f"vec4 hook() {{ vec4 c = {source}_tex({source}_pos); "
            f"return vec4(pow(clamp(c.rgb, 0.000001, 1.0), "
            f"vec3({power:.8f})), 1.0); }}")
    return (f"//!HOOK MAIN\n//!BIND {source}\n//!SAVE {target}\n"
            f"//!WIDTH {source}.w\n//!HEIGHT {source}.h\n{body}")


def _blur_block(source: str, target: str, axis: int, weights: list,
                step: float) -> str:
    center = se._norm_pdf(0.0, 4.0)
    total = center + 2.0 * float(sum(weights))
    shifts = []
    for index, weight in enumerate(weights):
        shift = int(round((index + 1) * step))
        if shift > 0:
            shifts.append((shift, float(weight)))
    lines = ["//!HOOK MAIN", f"//!BIND {source}", f"//!SAVE {target}",
             f"//!WIDTH {source}.w", f"//!HEIGHT {source}.h",
             f"const float C = {center / total:.8f};"]
    for index, (shift, weight) in enumerate(shifts):
        lines.append(f"const float W{index} = {weight / total:.8f};")
        lines.append(f"const float S{index} = {shift}.0;")
    body = ["vec4 fetch(vec2 off) {",
            f"  ivec2 p = ivec2(floor({source}_pos * {source}_size + off));",
            f"  p = clamp(p, ivec2(0), ivec2({source}_size) - 1);",
            f"  return {source}_mul * texelFetch({source}_raw, p, 0);",
            "}",
            "vec4 hook() {", "  vec4 acc = fetch(vec2(0.0)) * C;"]
    for index in range(len(shifts)):
        offset = (f"vec2(S{index}, 0.0)" if axis == 0
                  else f"vec2(0.0, S{index})")
        body.append(f"  acc += fetch({offset}) * W{index};")
        body.append(f"  acc += fetch(-{offset}) * W{index};")
    body += ["  return vec4(clamp(acc.rgb, 0.0, 1.0), 1.0);", "}"]
    return "\n".join(lines + body)


def blur_hook(preset, progress: float, canvas_width: int) -> str:
    """按 CPU `horizontal_blur` 的权重/步长生成单个全尺寸水平模糊 hook。"""
    strength = se._strength(preset, progress)
    cfg = preset.params["text"]["blur"]
    step = float(cfg["steps"]) * canvas_width / float(cfg["ref_width"])
    weights = [se._norm_pdf(index / strength * 13.0, 4.0)
               for index in range(1, int(np.floor(strength)) + 1)]
    center = se._norm_pdf(0.0, 4.0)
    total = center + 2.0 * float(sum(weights))
    lines = ["//!DESC snow-blur", "//!HOOK MAIN", "//!BIND HOOKED",
             f"const float C = {center / total:.8f};"]
    taps = 0
    for index, weight in enumerate(weights):
        shift = int(round((index + 1) * step))
        if shift <= 0:
            continue
        lines.append(f"const float W{taps} = {weight / total:.8f};")
        lines.append(f"const float S{taps} = {shift}.0;")
        taps += 1
    body = ["vec4 fetch(vec2 off) {",
            "  ivec2 p = ivec2(floor(HOOKED_pos * HOOKED_size + off));",
            "  p = clamp(p, ivec2(0), ivec2(HOOKED_size) - 1);",
            "  return HOOKED_mul * texelFetch(HOOKED_raw, p, 0);",
            "}", "vec4 hook() {", "  vec4 acc = fetch(vec2(0.0)) * C;"]
    for index in range(taps):
        body.append(f"  acc += fetch(vec2(S{index}, 0.0)) * W{index};")
        body.append(f"  acc += fetch(-vec2(S{index}, 0.0)) * W{index};")
    body += ["  return vec4(clamp(acc.rgb, 0.0, 1.0), 1.0);", "}"]
    return "\n".join(lines + body) + "\n"


def _stack_block(names: list[str], target: str) -> str:
    binds = "\n".join(f"//!BIND {name}" for name in names)
    expr = " * ".join(
        f"(vec4(1.0) - clamp({name}_tex({name}_pos), 0.0, 1.0))"
        for name in names)
    body = (f"vec4 hook() {{ vec4 r = vec4(1.0) - {expr}; "
            f"return vec4(clamp(r.rgb, 0.0, 1.0), 1.0); }}")
    return (f"//!HOOK MAIN\n{binds}\n//!SAVE {target}\n"
            f"//!WIDTH {names[0]}.w\n//!HEIGHT {names[0]}.h\n{body}")




def _output_block(source: str) -> str:
    body = f"vec4 hook() {{ return vec4({source}_tex({source}_pos).rgb, 1.0); }}"
    return (f"//!HOOK MAIN\n//!BIND HOOKED\n//!BIND {source}\n"
            f"//!WIDTH HOOKED.w\n//!HEIGHT HOOKED.h\n{body}")
    """按 CPU `horizontal_blur` 的权重/步长生成一个 libplacebo hook。"""
    strength = se._strength(preset, progress)
    cfg = preset.params["text"]["blur"]
    step = float(cfg["steps"]) * canvas_width / float(cfg["ref_width"])
    weights = [se._norm_pdf(index / strength * 13.0, 4.0)
               for index in range(1, int(np.floor(strength)) + 1)]
    center = se._norm_pdf(0.0, 4.0)
    total = center + 2.0 * float(sum(weights))
    taps = []
    lines = ["//!DESC snow-blur", "//!HOOK MAIN", "//!BIND HOOKED",
             f"const float CENTER = {center / total:.8f};"]
    for index, weight in enumerate(weights):
        shift = int(round((index + 1) * step))
        if shift <= 0:
            continue
        slot = len(taps)
        taps.append(shift)
        lines += [f"const float W{slot} = {weight / total:.8f};",
                  f"const float S{slot} = {shift}.0;"]
    body = ["vec4 fetch(vec2 off) {",
            "  ivec2 p = ivec2(floor(HOOKED_pos * HOOKED_size + off));",
            "  p = clamp(p, ivec2(0), ivec2(HOOKED_size) - 1);",
            "  return HOOKED_mul * texelFetch(HOOKED_raw, p, 0);",
            "}", "vec4 hook() {", "  vec4 acc = fetch(vec2(0.0)) * CENTER;"]
    for index in range(len(taps)):
        body += [f"  acc += fetch(vec2(S{index}, 0.0)) * W{index};",
                 f"  acc += fetch(vec2(-S{index}, 0.0)) * W{index};"]
    body += ["  return vec4(acc.rgb, 1.0);", "}"]
    return "\n".join(lines + body) + "\n"
