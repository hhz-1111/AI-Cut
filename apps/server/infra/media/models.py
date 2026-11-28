"""探测结果的数据结构。

这些对象是只读的 —— 探测出来的事实不该被改。
"""

from fractions import Fraction
from typing import Optional

# 帧率一致性的判定结果
CONSISTENT = "consistent"      # 声明帧率和实测帧率对得上
MISMATCH = "mismatch"          # 对不上，可能有问题
UNKNOWN = "unknown"            # 抽样不够，判不了


class FrameRate:
    """帧率。内部是分数，避免 29.97 这类值用 float 漂掉。"""

    __slots__ = ("value", "source")

    def __init__(self, value, source: str = ""):
        self.value = value if isinstance(value, Fraction) else Fraction(value)
        self.source = source

    @property
    def as_float(self) -> float:
        return float(self.value)

    @property
    def is_variable(self) -> bool:
        return False

    def __eq__(self, other) -> bool:
        if not isinstance(other, FrameRate):
            return NotImplemented
        return self.value == other.value

    def __hash__(self) -> int:
        return hash(self.value)

    def __str__(self) -> str:
        if self.value.denominator == 1:
            return str(self.value.numerator)
        return f"{self.as_float:.3f}"

    def __repr__(self) -> str:
        return f"FrameRate({self.value})"


class VideoStream:
    __slots__ = (
        "index", "codec", "profile", "width", "height",
        "pixel_format", "color_space", "color_range",
        "declared_fps", "average_fps", "nb_frames", "duration_sec", "rotation",
    )

    def __init__(self, **kwargs):
        for slot in self.__slots__:
            setattr(self, slot, kwargs.get(slot))

    @property
    def resolution(self) -> tuple[int, int]:
        return (self.width or 0, self.height or 0)

    @property
    def is_portrait(self) -> bool:
        return (self.height or 0) > (self.width or 0)

    def __repr__(self) -> str:
        return (f"VideoStream({self.codec} {self.width}x{self.height} "
                f"@{self.declared_fps} frames={self.nb_frames})")


class AudioStream:
    __slots__ = (
        "index", "codec", "sample_rate", "channels",
        "channel_layout", "bit_rate", "duration_sec",
    )

    def __init__(self, **kwargs):
        for slot in self.__slots__:
            setattr(self, slot, kwargs.get(slot))

    @property
    def is_mono(self) -> bool:
        return self.channels == 1

    def __repr__(self) -> str:
        return (f"AudioStream({self.codec} {self.sample_rate}Hz "
                f"{self.channels}ch {self.bit_rate}bps)")


class ContainerInfo:
    __slots__ = ("format_name", "duration_sec", "bit_rate", "size_bytes")

    def __init__(self, **kwargs):
        for slot in self.__slots__:
            setattr(self, slot, kwargs.get(slot))

    def __repr__(self) -> str:
        return f"ContainerInfo({self.format_name} {self.duration_sec:.2f}s)"


class FrameScan:
    """抽帧实测的结果。用来验证"声明的帧率"是不是真的。"""

    __slots__ = ("sample_size", "measured_fps", "min_gap_sec", "max_gap_sec", "consistent")

    def __init__(self, **kwargs):
        for slot in self.__slots__:
            setattr(self, slot, kwargs.get(slot))

    @property
    def is_regular(self) -> bool:
        return self.consistent == CONSISTENT

    def __repr__(self) -> str:
        return (f"FrameScan(n={self.sample_size} fps={self.measured_fps} "
                f"gap={self.min_gap_sec}~{self.max_gap_sec} {self.consistent})")


class KeyframeScan:
    """关键帧位置。精确 seek 和局部重渲染要用。"""

    __slots__ = ("count", "positions_sec", "average_interval_sec")

    def __init__(self, **kwargs):
        for slot in self.__slots__:
            setattr(self, slot, kwargs.get(slot))
        if self.count is None:
            self.count = 0
        if self.positions_sec is None:
            self.positions_sec = []

    def nearest_before(self, sec: float) -> Optional[float]:
        """不晚于 sec 的最近一个关键帧。渲染要从这里开始解。"""
        candidates = [p for p in self.positions_sec if p <= sec]
        return candidates[-1] if candidates else None

    def __repr__(self) -> str:
        return f"KeyframeScan(count={self.count} avg_interval={self.average_interval_sec})"


class MediaInfo:
    """一个媒体文件的完整探测结果。"""

    __slots__ = (
        "path", "container", "video", "audio",
        "frame_scan", "keyframes", "warnings",
    )

    def __init__(self, path, container, video, audio,
                 frame_scan=None, keyframes=None, warnings=None):
        self.path = path
        self.container = container
        self.video = video
        self.audio = audio
        self.frame_scan = frame_scan
        self.keyframes = keyframes
        self.warnings = warnings or []

    @property
    def has_video(self) -> bool:
        return self.video is not None

    @property
    def has_audio(self) -> bool:
        return self.audio is not None

    @property
    def duration_sec(self) -> float:
        return self.container.duration_sec or 0.0

    @property
    def fps(self) -> Fraction:
        """系统统一用这个帧率。优先用声明帧率。"""
        if self.video and self.video.declared_fps:
            return self.video.declared_fps.value
        return Fraction(30, 1)

    @property
    def frame_count(self) -> int:
        """真实帧数。优先用容器声明的，没有就用时长算。"""
        if self.video and self.video.nb_frames:
            return int(self.video.nb_frames)
        return int(round(self.duration_sec * float(self.fps)))

    @property
    def frame_count_matches_duration(self) -> bool:
        """声明的帧数和"时长×帧率"对不对得上。

        对不上说明源文件有问题，帧号定位会不准 —— 这是必须先拦住的。
        """
        if not self.video or not self.video.nb_frames:
            return False
        expected = self.duration_sec * float(self.fps)
        return abs(expected - self.video.nb_frames) <= 1

    def __repr__(self) -> str:
        return (f"MediaInfo({self.path.name} {self.video.resolution if self.video else '-'} "
                f"{self.fps}fps {self.frame_count}帧 {self.duration_sec:.2f}s)")
