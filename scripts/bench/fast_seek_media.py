"""T-02.10b 验收用的成片度量：解码成片、逐帧/逐帧包络比对、并排视频。

为什么单独一个文件：`bench_fast_seek.py` 要守 400 行硬上限（AGENTS.md）；
这里全是"吃 mp4 吐数字"的纯工具，不碰工程、不碰渲染流程。
"""

import subprocess
from pathlib import Path

import numpy as np

from server.infra.media import find_ffmpeg, probe

AUDIO_RATE = 8000


def durations(path: Path) -> dict:
    info = probe(path)
    return {"video_sec": round(info.video.duration_sec, 3),
            "audio_sec": round(info.audio.duration_sec, 3) if info.audio else 0.0,
            "container_sec": round(info.container.duration_sec, 3)}


def duration_diff(durations: dict) -> dict:
    return {key: round(abs(durations["old"][key] - durations["new"][key]), 3)
            for key in durations["old"]}


def frame_mae(old_path: Path, new_path: Path, size) -> dict:
    """流式解码两路成片，逐帧算 MAE —— 4 秒 720p 全读进内存会到 GB 级。"""
    width, height = size
    frame_size = width * height * 3
    old_proc, new_proc = _decoder(old_path), _decoder(new_path)
    means, worst, count = [], 0.0, 0
    try:
        while True:
            left = old_proc.stdout.read(frame_size)
            right = new_proc.stdout.read(frame_size)
            if len(left) != frame_size or len(right) != frame_size:
                break
            a = np.frombuffer(left, np.uint8)
            b = np.frombuffer(right, np.uint8)
            mae = float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())
            means.append(mae)
            worst = max(worst, mae)
            count += 1
    finally:
        for proc in (old_proc, new_proc):
            proc.stdout.close()
            proc.kill()
            proc.wait()
    return {"count_old": count, "count_new": count,
            "mean_mae": round(float(np.mean(means)), 4) if means else 0.0,
            "max_mae": round(worst, 4)}


def _decoder(path: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-i", str(path),
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _decode_audio(path: Path) -> np.ndarray:
    raw = subprocess.run(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-i", str(path),
         "-vn", "-f", "s16le", "-ac", "1", "-ar", str(AUDIO_RATE), "-"],
        capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32)


def audio_check(old_path: Path, new_path: Path, fps: float) -> dict:
    """音画同步：按帧切包络，比起播帧、最佳对齐帧和包络差。

    拍手/起播点在"每帧最大振幅"上是一个尖峰，帧号一致就说明没有漂。
    """
    per = int(round(AUDIO_RATE / fps))
    left, right = _decode_audio(old_path), _decode_audio(new_path)
    count = min(len(left), len(right)) // per
    env_old = np.abs(left[:count * per]).reshape(count, per).max(axis=1)
    env_new = np.abs(right[:count * per]).reshape(count, per).max(axis=1)
    best_lag = max(range(-5, 6), key=lambda lag: _dot(env_old, env_new, lag))
    return {"onset_old_frame": _onset(env_old), "onset_new_frame": _onset(env_new),
            "onset_diff_frames": abs(_onset(env_old) - _onset(env_new)),
            "best_lag_frames": best_lag,
            "envelope_mae": round(float(np.abs(env_old - env_new).mean()), 2)}


def _dot(left, right, lag: int) -> float:
    if lag >= 0:
        return float(np.dot(left[lag:], right[:len(right) - lag]))
    return float(np.dot(left[:len(left) + lag], right[-lag:]))


def _onset(env: np.ndarray) -> int:
    """第一个"明显响"的帧。阈值取 0.5 倍峰值 —— 只认电平跳变，不认静音底噪。"""
    loud = env > env.max() * 0.5
    return int(np.argmax(loud)) if loud.any() else 0


def side_by_side(old_path: Path, new_path: Path, size, target: Path) -> None:
    """并排视频：左旧右新，同一帧对齐，用来肉眼扫差异。"""
    width, height = size
    frame_size = width * height * 3
    old_proc, new_proc = _decoder(old_path), _decoder(new_path)
    writer = subprocess.Popen(
        [str(find_ffmpeg()), "-y", "-hide_banner", "-loglevel", "error",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width * 2}x{height}",
         "-r", "25", "-i", "-", "-c:v", "libx264", "-preset", "ultrafast",
         "-crf", "23", "-pix_fmt", "yuv420p", str(target)],
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while True:
            left = old_proc.stdout.read(frame_size)
            right = new_proc.stdout.read(frame_size)
            if len(left) != frame_size or len(right) != frame_size:
                break
            writer.stdin.write(left + right)
    finally:
        for proc in (old_proc, new_proc):
            proc.stdout.close()
            proc.kill()
            proc.wait()
        writer.stdin.close()
        writer.wait()
