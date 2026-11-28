"""时间轴的数据结构。

分工原则：
- 我们代码会读会改的字段 → 定义成 dataclass，有类型、有校验
- 前端传进来、我们只是原样存和用的字段（合成方式、字幕样式、动画参数）
  → 保持 dict 原样透传，不建模。给它们建模只是自找麻烦。

帧号一律 int，半开区间 [start_frame, end_frame)。
"""

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

from .clips import Clip, clips_of
from .timecode import parse_fps

def _pair(frames: list[int]) -> tuple[int, int]:
    if len(frames) != 2:
        raise ValueError(f"需要 [起点, 终点] 两个帧号，收到 {len(frames)} 个")
    return int(frames[0]), int(frames[1])


def _dict_or_empty(value) -> dict:
    """JSON 里的 null 和缺字段都当成空字典 —— 省得每处都写一遍判断。"""
    return dict(value) if value else {}


@dataclass
class Broll:
    """一段被空镜覆盖的区间。整个系统围着它转。"""

    id: str
    start_frame: int
    end_frame: int
    status: str = "manual"
    confidence: float = 1.0
    semantics: dict = field(default_factory=dict)
    asset: dict = field(default_factory=dict)
    fit: dict = field(default_factory=dict)
    transition_in: dict = field(default_factory=dict)
    transition_out: dict = field(default_factory=dict)
    overlays: list[dict] = field(default_factory=list)
    locked: bool = False

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame

    def covers(self, frame: int) -> bool:
        return self.start_frame <= frame < self.end_frame

    def overlaps(self, other: "Broll") -> bool:
        return self.start_frame < other.end_frame and other.start_frame < self.end_frame

    def asset_id(self) -> Optional[str]:
        return self.asset.get("asset_id")

    def has_asset(self) -> bool:
        return bool(self.asset.get("asset_id"))

    @classmethod
    def from_dict(cls, data: dict) -> "Broll":
        start, end = _pair([data["start_frame"], data["end_frame"]])
        return cls(
            id=data["id"],
            start_frame=start,
            end_frame=end,
            status=data.get("status", "manual"),
            confidence=float(data.get("confidence", 1.0)),
            semantics=dict(data.get("semantics", {})),
            asset=dict(data.get("asset", {})),
            fit=dict(data.get("fit", {})),
            transition_in=dict(data.get("transition_in", {})),
            transition_out=dict(data.get("transition_out", {})),
            overlays=list(data.get("overlays", [])),
            locked=bool(data.get("locked", False)),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "status": self.status,
            "confidence": self.confidence,
            "semantics": self.semantics,
            "asset": self.asset,
            "fit": self.fit,
            "transition_in": self.transition_in,
            "transition_out": self.transition_out,
            "overlays": self.overlays,
            "locked": self.locked,
        }


@dataclass
class SubtitleLine:
    """一条字幕。char_times 是字级时间，逐字动画要用。"""

    id: str
    start_frame: int
    end_frame: int
    text: str
    char_times: list[dict] = field(default_factory=list)
    highlight: list[dict] = field(default_factory=list)
    style_override: Optional[dict] = None
    pos_override: Optional[dict] = None
    locked: bool = False
    #: 来源：manual/generated/imported/digital_human/unknown（可选，旧数据没有）。
    origin: Optional[str] = None
    #: 生成来源信息（如 {kind:"script", asset_id, script_version}，可选）。
    source: Optional[dict] = None

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame

    def covers(self, frame: int) -> bool:
        return self.start_frame <= frame < self.end_frame

    def has_char_times(self) -> bool:
        return len(self.char_times) > 0

    @classmethod
    def from_dict(cls, data: dict) -> "SubtitleLine":
        start, end = _pair([data["start_frame"], data["end_frame"]])
        return cls(
            id=data["id"],
            start_frame=start,
            end_frame=end,
            text=str(data.get("text", "")),
            char_times=list(data.get("char_times", [])),
            highlight=list(data.get("highlight", [])),
            style_override=data.get("style_override"),
            pos_override=data.get("pos_override"),
            locked=bool(data.get("locked", False)),
            origin=data.get("origin"),
            source=data.get("source"),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "text": self.text,
            "char_times": self.char_times,
            "highlight": self.highlight,
            "style_override": self.style_override,
            "pos_override": self.pos_override,
            "locked": self.locked,
            "origin": self.origin,
            "source": self.source,
        }


@dataclass
class AudioTrack:
    """一条叠加音轨。kind=bgm 时 ducking 才有意义。"""

    id: str
    kind: str
    asset_id: str
    start_frame: int
    end_frame: int
    gain_db: float = 0.0
    loop: bool = False
    fade_in_frames: int = 0
    fade_out_frames: int = 0
    ducking: dict = field(default_factory=dict)
    segments: list[dict] = field(default_factory=list)
    #: 从素材的第几帧开始（段渲染从 BGM 中间开始时用）；0 = 从素材开头
    trim_start_frame: int = 0

    def wants_ducking(self) -> bool:
        return self.kind == "bgm" and bool(self.ducking.get("enabled"))

    def covers(self, frame: int) -> bool:
        return self.start_frame <= frame < self.end_frame

    @classmethod
    def from_dict(cls, data: dict) -> "AudioTrack":
        start, end = _pair([data["start_frame"], data["end_frame"]])
        return cls(
            id=data["id"],
            kind=data["kind"],
            asset_id=data["asset_id"],
            start_frame=start,
            end_frame=end,
            gain_db=float(data.get("gain_db", 0.0)),
            loop=bool(data.get("loop", False)),
            fade_in_frames=int(data.get("fade_in_frames", 0)),
            fade_out_frames=int(data.get("fade_out_frames", 0)),
            ducking=dict(data.get("ducking", {})),
            segments=list(data.get("segments", [])),
            trim_start_frame=int(data.get("trim_start_frame", 0) or 0),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "asset_id": self.asset_id,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "gain_db": self.gain_db,
            "loop": self.loop,
            "fade_in_frames": self.fade_in_frames,
            "fade_out_frames": self.fade_out_frames,
            "ducking": self.ducking,
            "segments": self.segments,
            "trim_start_frame": self.trim_start_frame,
        }


@dataclass
class Timeline:
    """唯一真相源。画面、字幕、音频的状态全在这里。"""

    project_id: str
    fps: Fraction
    duration_frames: int
    mode: str = "rework"
    canvas: dict = field(default_factory=dict)
    base: dict = field(default_factory=dict)
    brolls: list[Broll] = field(default_factory=list)
    subtitles: dict = field(default_factory=dict)
    audio_tracks: list[AudioTrack] = field(default_factory=list)
    image_overlays: list[dict] = field(default_factory=list)
    output: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    schema_version: str = "2.0"

    @classmethod
    def from_dict(cls, data: dict) -> "Timeline":
        """从工程 JSON 建时间轴。前端传过来的东西从这里进来。

        fps 在 JSON 里是字符串（to_dict 写的），这里统一转回 Fraction ——
        全项目帧率只有 Fraction 一种表示法，别让它以字符串形态流下去。
        """
        return cls(
            project_id=str(data["project_id"]),
            fps=parse_fps(data["fps"]),
            duration_frames=int(data["duration_frames"]),
            mode=str(data.get("mode", "rework")),
            canvas=_dict_or_empty(data.get("canvas")),
            base=_dict_or_empty(data.get("base")),
            brolls=[Broll.from_dict(item) for item in data.get("brolls") or []],
            subtitles=_dict_or_empty(data.get("subtitles")),
            audio_tracks=[AudioTrack.from_dict(item) for item in data.get("audio_tracks") or []],
            image_overlays=list(data.get("image_overlays") or []),
            output=_dict_or_empty(data.get("output")),
            meta=_dict_or_empty(data.get("meta")),
            schema_version=str(data.get("schema_version", "2.0")),
        )

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "mode": self.mode,
            "fps": str(self.fps),
            "duration_frames": self.duration_frames,
            "canvas": self.canvas,
            "base": self.base,
            "brolls": [b.to_dict() for b in self.brolls],
            "subtitles": self.subtitles,
            "audio_tracks": [a.to_dict() for a in self.audio_tracks],
            "image_overlays": self.image_overlays,
            "output": self.output,
            "meta": self.meta,
        }

    def clips(self) -> list[Clip]:
        """成片片段表。老工程没有 clips → 按 in_frame/out_frame 补一条。

        **不写回 base**：老工程 JSON 一个字节都不动，导出滤镜串才能逐字节不变。
        """
        return clips_of(self.base, self.duration_frames)

    @property
    def is_digital_human(self) -> bool:
        """数字人成片工程：字幕按文案整轨生成，不跟空镜区间走。

        只认 meta 里的回链（P2 建工程时写死）。智能换空镜工程没有这个字段，
        所以这条判断不会影响旧链路。
        """
        return bool(str(self.meta.get("digital_task_id") or ""))

    def broll_at(self, frame: int) -> Optional[Broll]:
        """这一帧被哪个空镜盖着。没被盖就返回 None。"""
        for broll in self.brolls:
            if broll.covers(frame):
                return broll
        return None

    def brolls_sorted(self) -> list[Broll]:
        return sorted(self.brolls, key=lambda b: b.start_frame)

    def covered_frames(self) -> int:
        return sum(b.frame_count for b in self.brolls)

    def covered_ratio(self) -> float:
        """空镜占了全片多少。太高会显得主播消失太久。"""
        if self.duration_frames <= 0:
            return 0.0
        return self.covered_frames() / self.duration_frames

    def audio_tracks_of(self, kind: str) -> list[AudioTrack]:
        return [t for t in self.audio_tracks if t.kind == kind]
