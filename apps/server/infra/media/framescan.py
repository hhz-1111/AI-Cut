"""抽样实测帧率，验证"声明的帧率"是不是真的。

为什么要做：ffprobe 声明的 r_frame_rate 是"这个容器声称的帧率"，
不代表每一帧真的等间隔。有些手机/软件导出的文件会声明 30fps 但实际是变帧率，
这种文件按帧号定位会漂，最后音画不同步。

做法：扫前 N 帧的时间戳，看间隔是否唯一。
"""

from fractions import Fraction

from .models import CONSISTENT, MISMATCH, UNKNOWN, FrameRate, FrameScan

# 抽多少帧就够了。300 帧 ≈ 10 秒，动静已经很明显。
DEFAULT_SAMPLE = 300

# 间隔差异超过这个比例就认为不是恒定帧率
TOLERANCE = 0.02


def scan_frames(probe_frames, declared_fps, sample_size: int = DEFAULT_SAMPLE) -> FrameScan:
    """probe_frames 是一个可迭代对象，每次吐出一个帧的时间戳（秒）。

    传迭代器而不是列表，是为了能在够数之后就不继续读了。
    """
    timestamps: list[float] = []
    for value in probe_frames:
        if len(timestamps) >= sample_size:
            break
        if value is None:
            continue
        timestamps.append(value)

    if len(timestamps) < 3:
        return FrameScan(sample_size=len(timestamps), measured_fps=None,
                         min_gap_sec=None, max_gap_sec=None, consistent=UNKNOWN)

    gaps = [round(b - a, 6) for a, b in zip(timestamps, timestamps[1:])]
    gaps = [g for g in gaps if g > 0]
    if len(gaps) < 2:
        return FrameScan(sample_size=len(timestamps), measured_fps=None,
                         min_gap_sec=None, max_gap_sec=None, consistent=UNKNOWN)

    min_gap, max_gap = min(gaps), max(gaps)
    median_gap = sorted(gaps)[len(gaps) // 2]
    measured = Fraction(round(1.0 / median_gap, 6)).limit_denominator(100000)

    return FrameScan(
        sample_size=len(timestamps),
        measured_fps=FrameRate(measured, "measured"),
        min_gap_sec=min_gap,
        max_gap_sec=max_gap,
        consistent=_judge(declared_fps, measured, min_gap, max_gap),
    )


def _judge(declared_fps, measured: Fraction, min_gap: float, max_gap: float) -> str:
    if declared_fps is None:
        return UNKNOWN

    declared_gap = 1.0 / float(declared_fps)
    if declared_gap <= 0:
        return UNKNOWN

    # 间隔本身就不整齐 —— 这是变帧率的直接证据
    spread = (max_gap - min_gap) / declared_gap
    if spread > TOLERANCE:
        return MISMATCH

    # 间隔整齐，但整体快慢和声明的不一样
    measured_gap = (min_gap + max_gap) / 2
    drift = abs(measured_gap - declared_gap) / declared_gap
    if drift > TOLERANCE:
        return MISMATCH

    return CONSISTENT
