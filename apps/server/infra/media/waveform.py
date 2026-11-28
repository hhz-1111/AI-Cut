"""音频波形 peaks：把整条音轨解成 PCM，按桶取 min/max 给前端画预览。

前端只要"这段音频大概长什么样"，不需要精确采样：8 kHz 单声道足够，
数据量小一个数量级，几十分钟的片子也只要几十毫秒。
缓存按「asset_id + mtime + size + bins」失效：拖进度条/切窗口会反复要同一份波形，
每次都重新解码整条音轨是纯浪费。
"""

import subprocess
from pathlib import Path
from ..project.cache_fs import cache_key
from ..project.json_io import read_json_or, write_json_atomic

import numpy as np

from .binaries import find_ffmpeg

#: bins 太小时波形糊成一片，太大时前端画不动、JSON 也变大。
WAVE_BINS_MIN = 200
WAVE_BINS_MAX = 20000
WAVE_BINS_DEFAULT = 2000

_SAMPLE_RATE = 8000
_INT16_SCALE = 32768.0
_CACHE_FOLDER = "waveforms"


def decode_pcm(source) -> np.ndarray:
    """整条音轨解成 int16 PCM。没有音轨或文件坏了都抛 RuntimeError，由接口翻成人话。"""
    command = [str(find_ffmpeg()), "-v", "error", "-i", str(source), "-vn",
               "-ac", "1", "-ar", str(_SAMPLE_RATE), "-f", "s16le", "-"]
    try:
        result = subprocess.run(command, check=True, capture_output=True)
    except (subprocess.CalledProcessError, OSError) as exc:
        raise RuntimeError("音频波形解码失败，这条素材可能没有音轨或文件已经损坏") from exc
    return np.frombuffer(result.stdout, dtype=np.int16)


def peak_buckets(pcm, bins: int) -> list[list[float]]:
    """把 PCM 切成 bins 段，每段取 min/max，归一化到 -1..1。

    段边界用整数乘除算，保证不重不漏。样本比桶少时多出来的桶给 0 平线，
    不能除零 —— 零点几秒的短音频前端也要能画。
    """
    samples = np.asarray(pcm, dtype=np.int16).reshape(-1)
    starts = (np.arange(bins) * samples.size) // bins
    ends = (np.arange(1, bins + 1) * samples.size) // bins
    peaks: list[list[float]] = []
    for start, end in zip(starts, ends):
        if end <= start:
            peaks.append([0.0, 0.0])
            continue
        chunk = samples[start:end]
        peaks.append([_normalize(chunk.min()), _normalize(chunk.max())])
    return peaks


def waveform_of(workspace, source, asset_id: str, bins: int) -> dict:
    """取波形：有缓存直接读，没有就解码算完落盘。"""
    target = _cache_path(workspace, source, asset_id, bins)
    cached = _load(target) if target.is_file() else None
    if cached is not None:
        return cached

    samples = decode_pcm(source)
    payload = {
        "peaks": peak_buckets(samples, bins),
        "bins": bins,
        "duration_sec": round(samples.size / _SAMPLE_RATE, 3),
    }
    _store(target, payload)
    return payload


def _normalize(value) -> float:
    return round(float(value) / _INT16_SCALE, 6)


def _load(target):
    """缓存坏了就当没命中，别让一个半截 JSON 把预览永远卡死。"""
    return read_json_or(target, None)


def _store(target, payload) -> None:
    """先写临时文件再替换，跑到一半被打断不会留下半截 JSON。"""
    write_json_atomic(target, payload, indent=None)


def _cache_path(workspace, source, asset_id: str, bins: int):
    stat = Path(source).stat()
    key = "|".join([asset_id, str(stat.st_mtime_ns), str(stat.st_size), str(bins)])
    digest = cache_key(key, digest_len=40)
    folder = Path(workspace) / _CACHE_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{digest}.json"
