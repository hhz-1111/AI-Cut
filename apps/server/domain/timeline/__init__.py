"""时间轴领域模型。

对外只暴露这几样，别的地方从这里 import，不要深入到子模块。
"""

from .models import AudioTrack, Broll, SubtitleLine, Timeline
from .timecode import (
    DEFAULT_FPS,
    format_timecode,
    frame_to_ms,
    frame_to_sec,
    ms_to_frame,
    parse_fps,
    parse_timecode,
    sec_to_frame,
)
from .validator import Issue, TimelineValidator, ValidationConfig, ValidationResult

__all__ = [
    "AudioTrack",
    "Broll",
    "DEFAULT_FPS",
    "Issue",
    "SubtitleLine",
    "Timeline",
    "TimelineValidator",
    "ValidationConfig",
    "ValidationResult",
    "format_timecode",
    "frame_to_ms",
    "frame_to_sec",
    "ms_to_frame",
    "parse_fps",
    "parse_timecode",
    "sec_to_frame",
]
