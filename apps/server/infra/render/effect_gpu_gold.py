"""gold 的整段批处理帧源：一行特效只起一条 ffmpeg / 一个 libplacebo 实例。

为什么不能逐帧：逐帧路径每帧要 4 次 libplacebo 调用（inner/outer × RGB/alpha），
每次固定开销约 1.14s（Vulkan 设备初始化，跟像素数无关），91 帧里 83% 的时间花在
这上面（docs/GPU_GOLD_1080P_BENCH.md）。libplacebo 的开销是按 **filter 实例**算的
（实测 4 个实例塞进一个进程并不省），所以把 4 条链塞进**一个 shader**（见
`gpu_gold_batch`）：输入是 4 个 ROI block 竖堆 + 末行 metadata，一次跑完整行。

逐帧的 radius/intensity 编码在末行像素里；失败时一帧都不产出（同 `GpuSnowRenderer`
语义）：所有会失败的步骤（素材、ffmpeg、输出长度）都在第一次 yield 之前做完。
"""

import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from ..media import find_ffmpeg
from . import gold_effect as ge
from .gpu import current as gpu_current
from .gpu_gold_batch import batch_material_hook, layout_of
from .gpu_rgba import combine_premultiplied

#: 两个线程池（拼输入 / 合成输出）共用的并发度；和 CPU 帧源的 4 路一致，
#: 再多会跟预览/出片抢线程，收益也不大。
WORKERS = 4
#: rawvideo 输入只需要一个帧率占位，跟实际帧率无关。
RAW_FPS = "30"


class GpuGoldBatchRenderer:
    """gold 的整段批处理帧来源；失败/不可用时不产出帧，让上层回 CPU。"""

    name = "gpu-libplacebo-gold-batch"

    def __init__(self, text_layers, assets, ffmpeg=None) -> None:
        self.text_layers = text_layers
        self.assets = assets
        self.ffmpeg = ffmpeg

    def frames(self, preset, spec):
        if spec.effect_id != "gold":
            return None
        if not gpu_current().available:
            return None
        try:
            yield from self._render(preset, spec)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return

    def _render(self, preset, spec):
        """拼输入 → 一条 ffmpeg → 逐帧合成；前两段失败就一帧都不产。"""
        progresses = _progresses(spec)
        text = self.text_layers.gold_text(spec)
        if text is None:
            return
        canvas = text.shape[:2]
        box = ge.effect_box(text)
        if box is None:
            return
        roi = ge.expand_box(box, ge.glow_margin(preset), canvas[1], canvas[0])
        local_box = (box[0] - roi[0], box[1] - roi[1], box[2] - roi[0], box[3] - roi[1])
        params = [_glow_params(preset, progress) for progress in progresses]
        layout = layout_of(preset, canvas[1], canvas[0],
                           roi[2] - roi[0], roi[3] - roi[1], params)
        premul = ge.premultiply(text[roi[1]:roi[3], roi[0]:roi[2]])
        with tempfile.TemporaryDirectory(prefix="cut-gpu-gold-batch-") as folder:
            root = Path(folder)
            source = root / "in.raw"
            _write_inputs(source, preset, self.assets, premul, local_box,
                          progresses, params, layout)
            output = root / "out.raw"
            if not _run_ffmpeg(self.ffmpeg, root, preset, layout, len(params),
                               source, output):
                return
            share = (preset, self.assets, premul, (local_box, box), roi, canvas)
            yield from _assemble(output, share, progresses, params, layout)


def _progresses(spec) -> list[float]:
    if spec.preview_progress:
        return list(spec.preview_progress)
    if not spec.anim_frames:
        return [1.0]
    return [frame / float(spec.anim_frames) for frame in range(spec.anim_frames + 1)]


def _glow_params(preset, progress: float) -> tuple[float, float, float, float]:
    """一帧的 (inner radius, inner intensity, outer radius, outer intensity)。"""
    return (ge._radius(preset, "inner", progress), ge._intensity(preset, "inner", progress),
            ge._radius(preset, "outer", progress), ge._intensity(preset, "outer", progress))


def _write_inputs(path: Path, preset, assets, premul, box, progresses, params,
                  layout) -> None:
    """按帧拼 4 个 block 写成一个 raw 文件；masks 是逐帧的，放线程池里算。"""
    share = (preset, assets, premul, box)
    with open(path, "wb") as handle, ThreadPoolExecutor(WORKERS) as pool:
        pending = []
        for progress, values in zip(progresses, params):
            pending.append(pool.submit(_input_frame, share, progress, values, layout))
            if len(pending) >= WORKERS:
                handle.write(pending.pop(0).result().tobytes())
        while pending:
            handle.write(pending.pop(0).result().tobytes())


def _input_frame(share, progress: float, values, layout) -> np.ndarray:
    """一帧的 4 块输入 + 末行 metadata；块顺序必须和 shader 的块号一致。"""
    preset, assets, premul, box = share
    noise, sweep = ge.masks(preset, assets, box, layout.roi_w, layout.roi_h, progress)
    frame = np.zeros((layout.input_h, layout.roi_w, 4), np.uint8)
    row = layout.roi_h
    _put(frame[0:row], premul[:, :, :3] * noise[:, :, None])
    _put(frame[row:2 * row], premul[:, :, :3] * sweep[:, :, None])
    alpha = premul[:, :, 3:] * noise[:, :, None]
    _put(frame[2 * row:3 * row], np.repeat(alpha, 3, axis=2))
    alpha = premul[:, :, 3:] * sweep[:, :, None]
    _put(frame[3 * row:4 * row], np.repeat(alpha, 3, axis=2))
    _meta_row(frame, values, layout)
    return frame


def _put(block: np.ndarray, rgb: np.ndarray) -> None:
    """和逐帧路径的 PNG 8bit 口径一致：clip → ×255 截断。"""
    block[:, :, :3] = np.clip(rgb, 0.0, 1.0) * 255.0
    block[:, :, 3] = 255


def _meta_row(frame: np.ndarray, values, layout) -> None:
    """末行 8 个像素：4 个参数各存 float32 原始字节（radius/intensity 必须逐位精确）。

    量化过的 radius 会把 floor(count)/round(shift) 翻到相邻的抽头上，整帧差几十/255。
    """
    row = frame[layout.input_h - 1]
    row[:, :3] = 0
    row[:, 3] = 255
    for index, value in enumerate(values):
        raw = np.float32(value).tobytes()
        row[2 * index, 0:3] = np.frombuffer(raw[:3], np.uint8)
        row[2 * index + 1, 0] = np.frombuffer(raw[3:], np.uint8)[0]


def _run_ffmpeg(ffmpeg, root: Path, preset, layout, total: int, source: Path,
                output: Path) -> bool:
    """一条 ffmpeg + 一个 libplacebo 实例跑完整行；输出长度不对就当失败。"""
    (root / "batch.hook").write_text(batch_material_hook(preset, layout), encoding="ascii")
    command = [
        str(ffmpeg or find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgba",
        "-s", f"{layout.roi_w}x{layout.input_h}", "-framerate", RAW_FPS,
        "-i", str(source),
        "-vf", "libplacebo=custom_shader_path=batch.hook:dithering=none",
        "-frames:v", str(total), "-f", "rawvideo", "-pix_fmt", "rgba", str(output)]
    try:
        done = subprocess.run(command, capture_output=True, cwd=root, timeout=1200)
    except (OSError, subprocess.SubprocessError):
        return False
    expected = total * layout.input_h * layout.roi_w * 4
    return (done.returncode == 0 and output.is_file()
            and output.stat().st_size == expected)


def _assemble(output: Path, share, progresses, params, layout):
    """读回 4 个 block 逐帧合成，产出直通 RGBA（画布/粒子/转直通仍在 CPU）。"""
    stride = layout.input_h * layout.roi_w * 4
    with open(output, "rb") as handle, ThreadPoolExecutor(WORKERS) as pool:
        pending = []
        for progress, values in zip(progresses, params):
            raw = handle.read(stride)
            if len(raw) != stride:
                return  # 输出被截断：宁可少帧让上层发现，也别把半段当成功
            pending.append(pool.submit(_output_frame, raw, share, progress, values, layout))
            if len(pending) >= WORKERS:
                yield pending.pop(0).result()
        while pending:
            yield pending.pop(0).result()


def _output_frame(raw, share, progress: float, values, layout) -> np.ndarray:
    """一帧：4 块 → 两层 → 画布 → 粒子滤色 → 直通 alpha。"""
    preset, assets, premul, (local_box, box), roi, canvas = share
    blocks = np.frombuffer(raw, np.uint8).reshape(layout.input_h, layout.roi_w, 4)
    row = layout.roi_h
    noise, sweep = ge.masks(preset, assets, local_box, layout.roi_w, layout.roi_h, progress)
    inner = _layer(values[0], values[1], blocks[0:row], blocks[2 * row:3 * row],
                   premul * noise[:, :, None], layout)
    outer = _layer(values[2], values[3], blocks[row:2 * row], blocks[3 * row:4 * row],
                   premul * sweep[:, :, None], layout)
    canvas_data = np.zeros((canvas[0], canvas[1], 4), np.float32)
    canvas_data[roi[1]:roi[3], roi[0]:roi[2]] = ge.over(inner, outer)
    dust = ge.particles(preset, assets, box, canvas[1], canvas[0], progress)
    return ge.to_straight_keep_light(ge.screen_rgb(canvas_data, dust))


def _layer(radius: float, intensity: float, rgb_block, alpha_block, source,
           layout) -> np.ndarray:
    """单层：GPU 辉光 + 源屏合。没辉光的帧直接返回源层（和逐帧路径修过的行为一致）。"""
    if radius <= 0.0 or intensity <= 0.0:
        return source
    rgb_glow = rgb_block[:, :, :3].astype(np.float32) / 255.0
    alpha_glow = alpha_block[:, :, 0:1].astype(np.float32) / 255.0
    rgb = 1.0 - (1.0 - rgb_glow) * (1.0 - source[:, :, :3])
    alpha = 1.0 - (1.0 - alpha_glow) * (1.0 - source[:, :, 3:4])
    return combine_premultiplied(rgb, alpha, clamp=False)
