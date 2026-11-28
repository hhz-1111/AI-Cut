"""数字人音频的 ffmpeg 解码/切割：只服务气口模块，不影响其他音频链路。"""

import math
import shutil
import subprocess
import tempfile
import wave
from array import array
from pathlib import Path

from ..media import find_ffmpeg, probe

SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2
FADE_MS = 5
TIMEOUT_SEC = 120.0


class AudioEditError(RuntimeError):
    """音频处理失败；消息直接给人看。"""


def decode_to_wav(source: Path, target: Path,
                  sample_rate: int | None = SAMPLE_RATE,
                  channels: int | None = 1) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    args = ["-i", str(source), "-vn", "-sample_fmt", "s16", "-f", "wav"]
    if channels:
        args[2:2] = ["-ac", str(channels)]
    if sample_rate:
        args[2:2] = ["-ar", str(sample_rate)]
    _run_ffmpeg([*args, str(target)])
    return target


def duration_sec(path: Path) -> float:
    try:
        return float(probe(path).duration_sec)
    except Exception as exc:  # noqa: BLE001 —— 统一交给 API 转中文错误
        raise AudioEditError(f"读不出音频时长：{exc}") from exc


def waveform(path: Path, bins: int = 600) -> list[float]:
    """给前端画波形用：按时间等分取峰值，归一化到 0–1。"""
    with tempfile.TemporaryDirectory(prefix="dh_wave_") as temp:
        wav = decode_to_wav(path, Path(temp) / "wave.wav")
        return _wav_waveform(wav, bins)


def _wav_waveform(path: Path, bins: int) -> list[float]:
    with wave.open(str(path), "rb") as reader:
        samples = array("h")
        samples.frombytes(reader.readframes(reader.getnframes()))
    if not samples:
        return []
    size = max(1, math.ceil(len(samples) / max(1, bins)))
    peaks: list[float] = []
    for start in range(0, len(samples), size):
        chunk = samples[start:start + size]
        peaks.append(float(max(abs(value) for value in chunk)))
    top = max(peaks) or 1.0
    return [round(peak / top, 3) for peak in peaks]



def render_cuts(source: Path, cuts: list, target: Path,
                fade_ms: int = FADE_MS) -> Path:
    """按要删除的区间重排音频；只删停顿，不碰语音。"""
    with tempfile.TemporaryDirectory(prefix="dh_breath_") as temp:
        wav = decode_to_wav(source, Path(temp) / "source.wav",
                            sample_rate=None, channels=None)
        keep = _keep_ranges(cuts, _wav_duration_ms(wav))
        out_wav = Path(temp) / "out.wav"
        _write_keep_wav(wav, out_wav, keep, fade_ms)
        _run_ffmpeg([
            "-i", str(out_wav), "-c:a", "libmp3lame", "-b:a", "320k",
            "-y", str(target),
        ])
    return target


def _keep_ranges(cuts: list, total_ms: int) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    cursor = 0
    for cut in sorted(cuts, key=lambda item: item.start_ms):
        start = max(cursor, min(int(cut.start_ms), total_ms))
        if start > cursor:
            ranges.append((cursor, start))
        cursor = max(cursor, min(int(cut.end_ms), total_ms))
    if cursor < total_ms:
        ranges.append((cursor, total_ms))
    return ranges


def _write_keep_wav(source: Path, target: Path, ranges: list[tuple[int, int]],
                    fade_ms: int) -> None:
    with wave.open(str(source), "rb") as reader:
        params = reader.getparams()
        if params.sampwidth != SAMPLE_WIDTH:
            raise AudioEditError("音频不是 16 位 PCM，暂时处理不了")
        samples = array("h")
        samples.frombytes(reader.readframes(params.nframes))
    rate = params.framerate
    channels = params.nchannels
    output = array("h")
    for start_ms, end_ms in ranges:
        start = max(0, min(int(round(start_ms * rate / 1000)), params.nframes))
        end = max(start, min(int(round(end_ms * rate / 1000)), params.nframes))
        chunk = samples[start * channels:end * channels]
        _fade_edges(chunk, rate, channels, fade_ms)
        output.extend(chunk)
    with wave.open(str(target), "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(SAMPLE_WIDTH)
        writer.setframerate(rate)
        writer.writeframes(output.tobytes())


def _fade_edges(chunk: array, rate: int, channels: int, fade_ms: int) -> None:
    fade = max(1, int(rate * fade_ms / 1000))
    frames = len(chunk) // max(1, channels)
    if frames <= 2 * fade:
        return
    for index in range(fade):
        gain = index / fade
        for channel in range(channels):
            chunk[index * channels + channel] = int(
                chunk[index * channels + channel] * gain)
            chunk[(frames - index - 1) * channels + channel] = int(
                chunk[(frames - index - 1) * channels + channel] * gain)


def _wav_duration_ms(path: Path) -> int:
    with wave.open(str(path), "rb") as reader:
        return int(round(reader.getnframes() * 1000 / reader.getframerate()))


def _run_ffmpeg(args: list[str]) -> None:
    command = [str(find_ffmpeg()), "-y", "-v", "error", *args]
    try:
        # errors="replace"：ffmpeg 的 stderr 可能夹着非本机编码的路径/字节，
        # 用 strict 解码会让 subprocess.run 自己抛 UnicodeDecodeError（以前一路冒到 500）。
        completed = subprocess.run(command, capture_output=True, text=True,
                                   errors="replace", timeout=TIMEOUT_SEC, check=False)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError) as exc:
        raise AudioEditError(f"音频处理失败：{exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or "").strip().splitlines()
        raise AudioEditError(f"音频处理失败：{detail[-1] if detail else 'ffmpeg 没有输出'}")
