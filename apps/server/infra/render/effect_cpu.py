"""CPU（numpy/opencv）整行特效帧来源：现有 snow/gold 实现，作为默认和 GPU 回退。"""

import os
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from ...domain.subtitle import REFERENCE_HEIGHT
from ...domain.subtitle.text_width import char_ratio
from .gold_effect import render_gold
from .snow_effect import render_snow

#: 每帧的 numpy/cv2 计算互相独立；4 路并行已能吃满常见 CPU，再多会抢预览/其他任务。
MAX_WORKERS = max(1, min(4, os.cpu_count() or 1))


class CpuNumpyRenderer:
    """逐帧产出 snow/gold 的 RGBA 数组；观感和以前完全一致。"""

    name = "cpu-numpy"

    def __init__(self, text_layers, assets) -> None:
        self.text_layers = text_layers
        self.assets = assets

    def frames(self, preset, spec):
        """逐帧产出 0..anim_frames（最后一帧 progress=1，就是定格态）；失败产出 None。

        文字层必须按帧顺序生成（字体/花字缓存不是线程安全的）；生成完再把纯像素
        计算丢进线程池，最多同时在飞 MAX_WORKERS 帧，内存不会一次堆 31 张 1080p。
        """
        progress_list = spec.preview_progress
        total = len(progress_list) if progress_list else spec.anim_frames + 1
        params = _params_for(preset, spec)
        rest_box = None if spec.effect_id == "gold" else _snow_rest_box(
            self.text_layers, spec, params)
        pending: deque = deque()
        pool = ThreadPoolExecutor(max_workers=MAX_WORKERS)
        try:
            for frame in range(total):
                if progress_list:
                    progress = progress_list[frame]
                else:
                    progress = (frame / float(spec.anim_frames)
                                if spec.anim_frames else 1.0)
                text = self._text_of(spec, params, progress)
                if text is None:
                    yield None
                    return
                pending.append(pool.submit(
                    self._render_of, preset, spec, text, frame, total, progress,
                    rest_box))
                if len(pending) >= MAX_WORKERS:
                    yield pending.popleft().result()
            while pending:
                yield pending.popleft().result()
        finally:
            pool.shutdown(wait=True)

    def _text_of(self, spec, params, progress):
        if spec.effect_id == "gold":
            return self.text_layers.gold_text(spec)
        return self.text_layers.snow_text(spec, params, progress)

    def _render_of(self, preset, spec, text, frame, total, progress, rest_box):
        if spec.effect_id == "gold":
            return render_gold(preset, self.assets, text, frame, total, progress)
        return render_snow(preset, self.assets, text, frame, total, rest_box, progress)


def _snow_rest_box(text_layers, spec, params):
    """雪花 quad / 辉光的范围：整行所有字都在时的「行矩形」，不是墨迹框。

    剪映 `_preProcess` 用的是每个字的 advance 矩形（`cur_rect`），比墨迹宽一截；
    用墨迹框会让 quad 窄 10% 左右、雪花整体偏小偏稀（绿幕实测 §6/§14.7）。
    花字先用整行墨迹框（字母矩形要另外从 sprites 取，待确认后再做）。
    """
    box = text_layers.snow_rest_box(spec, params)
    width = float(params["letters"].get("_line_width", 0.0))
    if box is None or width <= 0 or spec.huazi is not None:
        return box
    center = (box[0] + box[2]) / 2.0
    return (int(round(center - width / 2)), box[1],
            int(round(center + width / 2)), box[3])


def _params_for(preset, spec) -> dict:
    """snow 逐字规则要的曲线对象和行宽，塞进参数副本里（不改共享的配置）。"""
    params = dict(preset.params)
    if "letters" in params:
        letters = dict(params["letters"])
        letters["alpha_curve_object"] = preset.curves[letters["alpha_curve"]]
        letters["_line_width"] = _line_width(spec)
        params["letters"] = letters
    return params


def _line_width(spec) -> float:
    """整行推进宽：逐字宽 + 字距（ASS 的 Spacing 是像素，按画布高度缩）。"""
    ink = float(spec.ink_height)
    width = sum(char_ratio(char) for char in spec.text) * ink
    width *= float(getattr(spec.style, "width_scale", 1.0))
    spacing = float(getattr(spec.style, "letter_spacing", 0.0) or 0.0)
    spacing *= float(spec.canvas_h) / REFERENCE_HEIGHT
    return width + spacing * max(len(spec.text) - 1, 0)
