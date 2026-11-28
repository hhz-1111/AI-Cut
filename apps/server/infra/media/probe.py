"""调用 ffprobe，把它的输出翻译成我们自己的模型。

外面的人只该看到 probe() 和 ProbeOptions。ffprobe 的 JSON 长什么样，
不该漏到上层去。
"""

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ...domain.timeline.timecode import parse_fps
from .binaries import find_ffprobe
from .models import (
    MISMATCH,
    AudioStream,
    ContainerInfo,
    FrameRate,
    KeyframeScan,
    MediaInfo,
    VideoStream,
)
from .framescan import DEFAULT_SAMPLE, scan_frames


class ProbeError(RuntimeError):
    """探测失败。消息要说人话。"""


@dataclass(frozen=True)
class ProbeOptions:
    # 帧率实测默认开 —— 它存在的意义就是"验证声明是否可信"，按需开等于没有
    verify_frame_rate: bool = True
    sample_frames: int = DEFAULT_SAMPLE
    # 关键帧默认不扫：只在做精确 seek / 局部重渲染时才需要
    scan_keyframes: bool = False
    timeout_sec: float = 120.0


@dataclass
class _RawProbe:
    container: dict = field(default_factory=dict)
    video: dict = field(default_factory=dict)
    audio: dict = field(default_factory=dict)


def probe(path: str | Path, options: ProbeOptions | None = None) -> MediaInfo:
    """探测一个媒体文件。"""
    options = options or ProbeOptions()
    target = Path(path)
    if not target.is_file():
        raise ProbeError(f"文件不存在：{target}")

    raw = _run_probe(target, options)
    if not raw.video and not raw.audio:
        raise ProbeError(f"这个文件里没有视频也没有音频，可能不是媒体文件：{target.name}")

    container = _build_container(raw.container)
    video = _build_video(raw.video) if raw.video else None

    if options.verify_frame_rate and video is not None:
        frame_scan = _measure_frames(target, video, options)
    else:
        frame_scan = None

    audio = _build_audio(raw.audio) if raw.audio else None
    keyframes = _scan_keyframes(target, options) if options.scan_keyframes else None

    info = MediaInfo(
        path=target,
        container=container,
        video=video,
        audio=audio,
        frame_scan=frame_scan,
        keyframes=keyframes,
    )
    info.warnings = _collect_warnings(info)
    return info


def _run_probe(target: Path, options: ProbeOptions) -> _RawProbe:
    command = [
        str(find_ffprobe()),
        "-v", "error",
        "-show_format",
        "-show_streams",
        "-of", "json",
        str(target),
    ]
    output = _run(command, options.timeout_sec, f"读取文件信息失败：{target.name}")

    try:
        payload = json.loads(output or "{}")
    except json.JSONDecodeError as exc:
        raise ProbeError(f"ffprobe 返回的内容看不懂，可能文件损坏：{target.name}") from exc

    raw = _RawProbe(container=payload.get("format", {}))
    for stream in payload.get("streams", []):
        kind = stream.get("codec_type")
        if kind == "video" and not raw.video:
            raw.video = stream
        elif kind == "audio" and not raw.audio:
            raw.audio = stream
    return raw


def _run(command: list[str], timeout_sec: float, error_hint: str) -> str:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(f"{error_hint}（超时 {timeout_sec:.0f} 秒）") from exc
    except OSError as exc:
        raise ProbeError(f"{error_hint}（{exc}）") from exc

    stdout = completed.stdout.decode("utf-8", errors="replace")
    if completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ProbeError(f"{error_hint}\n{stderr[:500]}")
    return stdout


def _build_container(raw: dict) -> ContainerInfo:
    return ContainerInfo(
        format_name=raw.get("format_name") or "",
        duration_sec=_to_float(raw.get("duration")) or 0.0,
        bit_rate=_to_int(raw.get("bit_rate")),
        size_bytes=_to_int(raw.get("size")),
    )


def _build_video(raw: dict) -> VideoStream:
    return VideoStream(
        index=_to_int(raw.get("index")),
        codec=raw.get("codec_name") or "",
        profile=raw.get("profile"),
        width=_to_int(raw.get("width")) or 0,
        height=_to_int(raw.get("height")) or 0,
        pixel_format=raw.get("pix_fmt"),
        color_space=raw.get("color_space"),
        color_range=raw.get("color_range"),
        declared_fps=_to_fps(raw.get("r_frame_rate")),
        average_fps=_to_fps(raw.get("avg_frame_rate")),
        nb_frames=_to_int(raw.get("nb_frames")),
        duration_sec=_to_float(raw.get("duration")),
        rotation=_read_rotation(raw),
    )


def _build_audio(raw: dict) -> AudioStream:
    return AudioStream(
        index=_to_int(raw.get("index")),
        codec=raw.get("codec_name") or "",
        sample_rate=_to_int(raw.get("sample_rate")),
        channels=_to_int(raw.get("channels")),
        channel_layout=raw.get("channel_layout"),
        bit_rate=_to_int(raw.get("bit_rate")),
        duration_sec=_to_float(raw.get("duration")),
    )


def _measure_frames(target: Path, video: VideoStream, options: ProbeOptions):
    declared = video.declared_fps.value if video.declared_fps else None
    timestamps = _iter_frame_timestamps(target, options)
    return scan_frames(timestamps, declared, options.sample_frames)


def _iter_frame_timestamps(target: Path, options: ProbeOptions):
    """逐行读帧时间戳。用迭代器是为了够数就停，不把大文件全读进内存。"""
    command = [
        str(find_ffprobe()),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "frame=pts_time",
        "-of", "csv=p=0",
        str(target),
    ]
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return

    try:
        assert process.stdout is not None
        for line in process.stdout:
            text = line.decode("utf-8", errors="replace").strip().rstrip(",")
            value = _to_float(text)
            if value is not None:
                yield value
    finally:
        process.stdout and process.stdout.close()
        process.wait(timeout=options.timeout_sec)


def _scan_keyframes(target: Path, options: ProbeOptions) -> KeyframeScan:
    command = [
        str(find_ffprobe()),
        "-v", "error",
        "-select_streams", "v:0",
        "-skip_frame", "nokey",
        "-show_entries", "frame=pts_time",
        "-of", "csv=p=0",
        str(target),
    ]
    output = _run(command, options.timeout_sec, f"读取关键帧失败：{target.name}")
    positions = [v for v in (_to_float(line) for line in output.splitlines()) if v is not None]

    interval = None
    if len(positions) > 1:
        interval = (positions[-1] - positions[0]) / (len(positions) - 1)

    return KeyframeScan(count=len(positions), positions_sec=positions,
                        average_interval_sec=interval)


def _collect_warnings(info: MediaInfo) -> list[str]:
    """把探测到的隐患翻译成剪辑师能看懂的话。"""
    messages: list[str] = []

    if info.video and not info.frame_count_matches_duration:
        messages.append(
            f"声明的帧数（{info.video.nb_frames}）和「时长×帧率」"
            f"（{info.duration_sec * float(info.fps):.0f}）对不上，"
            f"按帧号定位可能不准，建议先转成恒定帧率"
        )

    if info.frame_scan and info.frame_scan.consistent == MISMATCH:
        messages.append(
            f"检测到可变帧率：声明 {info.video.declared_fps}，"
            f"实测约 {info.frame_scan.measured_fps}，"
            f"帧间隔在 {info.frame_scan.min_gap_sec:.4f}~{info.frame_scan.max_gap_sec:.4f} 秒之间浮动。"
            f"必须先转成恒定帧率，否则音画会不同步"
        )

    if info.audio and info.audio.is_mono:
        messages.append("音轨是单声道，做 BGM 混音时人声音量和底噪要小心处理")

    if info.audio and info.audio.bit_rate and info.audio.bit_rate < 64000:
        messages.append(f"音轨码率只有 {info.audio.bit_rate // 1000} kbps，音质偏低")

    return messages


def _read_rotation(raw: dict) -> int:
    """旋转信息可能藏在 tags 里，也可能在 side_data 里，两处都查。"""
    tags = raw.get("tags") or {}
    if "rotate" in tags:
        return int(_to_float(tags["rotate"]) or 0)

    for side in raw.get("side_data_list") or []:
        if "rotation" in side:
            return int(_to_float(side["rotation"]) or 0)
    return 0


def _to_float(value) -> float | None:
    if value in (None, "", "N/A"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value) -> int | None:
    number = _to_float(value)
    return int(number) if number is not None else None


def _to_fps(value) -> FrameRate | None:
    """ffprobe 给的是 "30/1" 这种字符串。统一转成 FrameRate，不要漏出裸 Fraction。"""
    if not value or value in ("0/0", "N/A"):
        return None
    try:
        return FrameRate(parse_fps(str(value)), "declared")
    except (ValueError, ZeroDivisionError):
        return None
