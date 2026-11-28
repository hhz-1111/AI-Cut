"""媒体探测。外面只 import 这里，不要深入到子模块。"""

from .binaries import BinaryNotFound, Toolchain, find_ffmpeg, find_ffprobe, find_toolchain
from .details import FFprobeMediaProbe
from .exports import ExportError, deliver
from .library import (
    FileLibraryFactory,
    LibraryEntry,
    LocalLibrary,
    MediaAsset,
    describe_assets,
    media_kind,
)
from .models import (
    CONSISTENT,
    MISMATCH,
    UNKNOWN,
    AudioStream,
    ContainerInfo,
    FrameRate,
    FrameScan,
    KeyframeScan,
    MediaInfo,
    VideoStream,
)
from .naming import free_path, safe_filename
from .probe import ProbeError, ProbeOptions, probe
from .scan_cache import cached_library
from .waveform import (
    WAVE_BINS_DEFAULT,
    WAVE_BINS_MAX,
    WAVE_BINS_MIN,
    decode_pcm,
    peak_buckets,
    waveform_of,
)

__all__ = [
    "AudioStream",
    "BinaryNotFound",
    "CONSISTENT",
    "ContainerInfo",
    "ExportError",
    "FFprobeMediaProbe",
    "FileLibraryFactory",
    "FrameRate",
    "FrameScan",
    "KeyframeScan",
    "LibraryEntry",
    "LocalLibrary",
    "MISMATCH",
    "MediaAsset",
    "MediaInfo",
    "ProbeError",
    "ProbeOptions",
    "Toolchain",
    "UNKNOWN",
    "VideoStream",
    "WAVE_BINS_DEFAULT",
    "WAVE_BINS_MAX",
    "WAVE_BINS_MIN",
    "cached_library",
    "decode_pcm",
    "describe_assets",
    "deliver",
    "find_ffmpeg",
    "find_ffprobe",
    "find_toolchain",
    "free_path",
    "media_kind",
    "peak_buckets",
    "probe",
    "safe_filename",
    "waveform_of",
]
