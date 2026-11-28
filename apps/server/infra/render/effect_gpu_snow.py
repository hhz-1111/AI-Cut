"""snow 的 GPU 帧来源：CPU 文字/粒子 + libplacebo 材质。

为什么文字和粒子仍用 CPU：文字栅格化依赖字体/ASS，粒子是已有序列贴图；
真正重的是 7 级辉光/扫光/屏幕合成，那部分放 GPU。这样观感和 CPU 版本一致
（已验证 <1/255），也保留回退。
"""

import tempfile
from pathlib import Path

import numpy as np

from . import snow_effect as se
from .effect_cpu import _params_for, _snow_rest_box
from .gpu_rgba import (alpha_plane, combine_premultiplied, read_rgba_png,
                       write_rgba_png)
from .gpu_shader import run_png_shader
from .gpu_snow import material_hook




class GpuSnowRenderer:
    """snow GPU frame source."""

    name = "gpu-libplacebo"

    def __init__(self, text_layers, assets) -> None:
        self.text_layers = text_layers
        self.assets = assets

    def frames(self, preset, spec):
        if spec.effect_id != "snow":
            return None
        progress_list = spec.preview_progress
        total = len(progress_list) if progress_list else spec.anim_frames + 1
        params = _params_for(preset, spec)
        rest_box = _snow_rest_box(self.text_layers, spec, params)
        if rest_box is None:
            return None
        canvas_h, canvas_w = spec.canvas_h, spec.canvas_w
        roi = se.expand_box(rest_box, se.GLOW_MARGIN, canvas_w, canvas_h)
        local_box = (rest_box[0] - roi[0], rest_box[1] - roi[1],
                     rest_box[2] - roi[0], rest_box[3] - roi[1])
        roi_h, roi_w = roi[3] - roi[1], roi[2] - roi[0]
        rgb_frames, alpha_frames, metas = [], [], []
        for frame in range(total):
            progress = (progress_list[frame] if progress_list
                        else frame / float(spec.anim_frames)
                        if spec.anim_frames else 1.0)
            text = self.text_layers.snow_text(spec, params, progress)
            if text is None:
                return None
            crop = text[roi[1]:roi[3], roi[0]:roi[2]]
            rgb, alpha = self._inputs(preset, crop, local_box, progress, canvas_w)
            rgb_frames.append(rgb)
            alpha_frames.append(alpha)
            metas.append(progress)
        with tempfile.TemporaryDirectory(prefix="cut-gpu-snow-") as folder:
            root = Path(folder)
            for frame in range(total):
                material = self._material(preset, rgb_frames[frame][:-1],
                                          alpha_frames[frame][:-1],
                                          local_box, roi_w, roi_h, frame,
                                          metas[frame], root)
                if material is None:
                    return None
                sprite = se.snow_sprites(preset, self.assets, rest_box, canvas_w,
                                         canvas_h, metas[frame])
                canvas = np.zeros((canvas_h, canvas_w, 4), np.float32)
                canvas[roi[1]:roi[3], roi[0]:roi[2]] = material
                yield se.to_straight(se.over(canvas, sprite))

    def _material(self, preset, rgb_in, alpha_in, box, width, height, frame,
                  progress, root):
        rgb_src = root / f"{frame}_rgb.png"
        alpha_src = root / f"{frame}_a.png"
        rgb_dst = root / f"{frame}_rgb_out.png"
        alpha_dst = root / f"{frame}_a_out.png"
        if not (write_rgba_png(rgb_src, rgb_in)
                and write_rgba_png(alpha_src, alpha_in)):
            return None
        if not (run_png_shader(rgb_src, rgb_dst, material_hook(
                    preset, progress, box, width, height))
                and run_png_shader(alpha_src, alpha_dst, material_hook(
                    preset, progress, box, width, height, alpha=True))):
            return None
        rgb = read_rgba_png(rgb_dst)
        alpha = read_rgba_png(alpha_dst)
        if rgb is None or alpha is None:
            return None
        return combine_premultiplied(rgb[:, :, :3], alpha[:, :, :1])

    def _inputs(self, preset, crop, box, progress, canvas_width):
        premul = se.premultiply(crop)
        separated = se.rgb_separation(preset, premul, box, progress)
        blurred = se.horizontal_blur(preset, separated, box,
                                     canvas_width, progress)
        height, width = crop.shape[:2]
        rgb = np.zeros((height + 1, width, 4), np.float32)
        rgb[:height, :, :3] = blurred[:, :, :3]
        rgb[:height, :, 3] = 1.0
        alpha = np.zeros((height + 1, width, 4), np.float32)
        alpha[:height, :, :3] = alpha_plane(blurred)
        alpha[:height, :, 3] = 1.0
        values = [max(se._glow_intensity(preset, "outer", progress) * 0.5, 0.0) ** (1.0 / 2.4),
                  max(se._glow_intensity(preset, "inner", progress) * 0.5, 0.0) ** (1.0 / 2.4),
                  se.curve(preset, preset.params["text"]["sweep"]["curve"], progress)]
        for index, value in enumerate(values):
            rgb[height, index, 3] = value
            alpha[height, index, 3] = value
        rgb[height, :, 3] = 1.0
        alpha[height, :, 3] = 1.0
        rgb[height, 3:, :] = 0.0
        alpha[height, 3:, :] = 0.0
        return rgb, alpha

