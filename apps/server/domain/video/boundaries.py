"""空镜区间外边界复核：边界 ±N 帧里找真切点，找到才挪，找不到不动。

为什么要这一步：切镜头（PySceneDetect）给的边界是"内容变化最大"的那一帧，
硬切本来就在帧上；但软切、或者检测器把切点记到前一帧/后一帧时，边界就差 1~2 帧。
用户 2026-11-14 的要求是空镜覆盖**精确到帧**（不多盖口播、不少盖空镜），
所以对每个区间的首尾各看 ±radius 帧的逐帧画面差，峰值落在别处且够强才挪。

为什么"无峰不动"：外边界默认一帧不动（用户决定）。这里只是纠错，不是重切；
找不到明显切点就保持原边界，宁可差一帧也不硬挪。

为什么 refiner 由外面传：domain 不碰 ffmpeg/opencv，具体怎么算灰差在 infra
（infra/video/boundary.py）。domain 只认"给我边界附近差最大的那一帧"这个约定。
"""

from dataclasses import dataclass
from typing import Protocol

from .brolls import BrollInterval, DetectionConfig


@dataclass(frozen=True)
class BoundaryPeak:
    """边界附近逐帧画面差最大的那一帧。strength 是 0~255 的平均灰度绝对差。"""

    frame: int
    strength: float


class BoundaryRefiner(Protocol):
    """找 boundary 附近（±radius 帧）最像真切点的一帧。找不到返回 None。"""

    def __call__(self, video: str, boundary_frame: int, radius: int,
                 fps) -> BoundaryPeak | None: ...


def refine_boundaries(video: str, intervals: list[BrollInterval], fps,
                      refiner: BoundaryRefiner,
                      config: DetectionConfig | None = None
                      ) -> tuple[list[BrollInterval], tuple[str, ...]]:
    """复核每个区间的首尾边界，返回 (新区间, 要告诉用户的提醒)。

    每个边界最多挪 radius 帧；没找到峰、或峰就在边界上、或挪了会让区间变空，
    都保持原样。挪动只发生在边界附近，区间之间的口播镜头不会被吃掉。
    """
    settings = config or DetectionConfig()
    radius = max(int(settings.boundary_radius_frames), 0)
    if radius <= 0 or not intervals:
        return intervals, ()

    moved = 0
    refined: list[BrollInterval] = []
    for interval in intervals:
        start = _refine_edge(video, interval.start_frame, radius,
                             settings.boundary_min_peak, fps, refiner)
        end = _refine_edge(video, interval.end_frame, radius,
                           settings.boundary_min_peak, fps, refiner)
        if not (0 <= start < end):
            refined.append(interval)
            continue
        moved += int(start != interval.start_frame) + int(end != interval.end_frame)
        refined.append(BrollInterval(start_frame=start, end_frame=end,
                                     confidence=interval.confidence,
                                     shots=interval.shots,
                                     reasons=interval.reasons))
    if not moved:
        return refined, ()
    return refined, (f"边界复核：{moved} 处边界按画面差微调（最多 {radius} 帧）",)


def _refine_edge(video: str, boundary: int, radius: int, min_peak: float,
                 fps, refiner: BoundaryRefiner) -> int:
    """一个边界：峰不在边界且够强就挪过去；其余情况一律保持不动。"""
    try:
        peak = refiner(video, boundary, radius, fps)
    except Exception:  # noqa: BLE001 —— 复核只是纠错，读不了帧不能把整条检测搞挂
        return boundary
    if peak is None or peak.frame == boundary:
        return boundary
    if peak.strength < min_peak or abs(peak.frame - boundary) > radius:
        return boundary
    return int(peak.frame)
