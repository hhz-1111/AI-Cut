"""量测用的抽帧：按帧号取源片画面，读成原始 RGB。

单独一层的理由：这里只有副作用（跑 ffmpeg、读像素），跟"量什么"无关；
`style_measure.py` 只管算法，测试里也能单独换掉抽帧。
"""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import numpy as np

from ..media import ProbeOptions, find_ffmpeg, probe
from .reference_render import MeasureError

#: 一次 ffmpeg 最多抽多少帧。整批 126 帧会让 ffmpeg 的 rawvideo 输出报
#: "Cannot allocate memory"（实测），分 32 帧一块既省内存也不慢。
BATCH_FRAMES = 32


def probe_video(video):
    """探测源片。读不出来是源片的问题，换成给人看的话往上报。"""
    try:
        info = probe(video, ProbeOptions(verify_frame_rate=False))
    except Exception as exc:  # noqa: BLE001 —— 探测失败的原始消息对排查有用
        raise MeasureError(f"读不了这条源片，量不了字幕样式：{exc}") from exc
    if not info.has_video:
        raise MeasureError("源片里没有画面，量不了字幕样式")
    return info


def read_frames(video, frames, canvas, fps, options) -> list[np.ndarray]:
    """抽一批帧，保持传入顺序。

    先试"一次 ffmpeg 解码整片 + 按帧号筛出来"：以前每帧起一个 ffmpeg，
    21 行 × 6 帧 = 126 个进程，光启动就六七秒。批量失败（片子短/帧号对不上）
    再退回逐帧老路径，结果一样。
    """
    if not frames:
        return []
    batch = _read_batch(video, frames, canvas, options)
    if batch is not None:
        return batch
    with ThreadPoolExecutor(max_workers=max(1, min(4, len(frames)))) as pool:
        return list(pool.map(
            lambda frame: _read_frame(video, frame, canvas, fps, options), frames))


def _read_batch(video, frames, canvas, options) -> list[np.ndarray] | None:
    """一次解码整片、按帧号 select。失败返回 None，调用方退回逐帧路径。

    分块（每块 32 帧）是因为一次要 126 帧时 ffmpeg 的 rawvideo 输出会报
    "Cannot allocate memory"（实测）；小块的输出还是同样像素。
    """
    width, height = canvas
    wanted = sorted({int(frame) for frame in frames})
    frame_bytes = width * height * 3
    pictures: dict[int, np.ndarray] = {}
    for start in range(0, len(wanted), BATCH_FRAMES):
        chunk = wanted[start:start + BATCH_FRAMES]
        raw = _select_raw(video, chunk, min(max(options.frame_timeout_sec, 120), 600))
        if raw is None or len(raw) != frame_bytes * len(chunk):
            return None
        block = np.frombuffer(raw, dtype=np.uint8).reshape(
            len(chunk), height, width, 3)
        for index, frame in enumerate(chunk):
            pictures[frame] = block[index]
    return [pictures[int(frame)] for frame in frames]


def _select_raw(video, wanted: list[int], timeout_sec: float) -> bytes | None:
    """跑一次 ffmpeg，把这几帧按顺序吐成 rawvideo。失败返回 None。"""
    selector = "+".join(f"eq(n\\,{frame})" for frame in wanted)
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               "-i", str(video), "-vf", f"select={selector}",
               "-fps_mode", "passthrough", "-frames:v", str(len(wanted)),
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout_sec)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _read_frame(video, frame: int, canvas, fps: Fraction, options) -> np.ndarray:
    """先走输入侧快进；快进抽不出来再退回逐帧扫（一定出图，只是慢）。"""
    width, height = canvas
    seconds = max(float(Fraction(frame, 1) / fps) - 0.5 / float(fps), 0.0)
    raw = _ffmpeg_raw(["-ss", f"{seconds:.6f}", "-i", str(video)], canvas, options)
    if len(raw) != width * height * 3:
        raw = _ffmpeg_raw(["-i", str(video), "-vf", f"select=eq(n\\,{frame})"],
                          canvas, options)
    if len(raw) != width * height * 3:
        raise MeasureError(f"第 {frame} 帧抽不出来，量不了字幕样式")
    return np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)


def _ffmpeg_raw(input_args: list[str], canvas, options) -> bytes:
    width, height = canvas
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               *input_args, "-frames:v", "1", "-f", "rawvideo",
               "-pix_fmt", "rgb24", "-"]
    try:
        return subprocess.run(command, capture_output=True,
                              timeout=options.frame_timeout_sec).stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MeasureError(f"抽帧失败（FFmpeg 跑不起来）：{exc}") from exc
