"""边界复核的本地实现：逐帧灰度差找真切点。

为什么在 infra：要解码视频、算像素差（opencv/ffmpeg 都是具体实现），domain 只认
"给我边界附近差最大的那一帧"这个约定（AGENTS.md §3.2）。

**为什么顺序解码整条片，不用快速 seek**：边界复核要的是**绝对帧号**。快速 seek
抽帧受封装/时间基影响，实测会偶发抽到前一帧（见 vision.py 的修复记录）；复核
本身如果再引入一条"帧号可能偏"的路径，就等于用一个不确定去修另一个不确定。
顺序解码贵一点（一条 43 秒 1080p 片约 2~3 秒），但一条片只解一遍（按文件
mtime/大小缓存），跟一次模型调用的十几秒比不算什么。

灰差怎么算：缩到 160 宽、转灰度、跟上一帧求平均绝对差（0~255）。硬切的实测值
是 54~96，普通动作/手持晃动在 0~8，18 的门槛正好把"真切点"和"画面在动"分开。
"""

import os

import cv2
import numpy as np

from ...domain.video.boundaries import BoundaryPeak

#: 算灰差前把画面缩到多宽。只用来找切点，不需要原分辨率（缩了还更抗噪）。
WORK_WIDTH = 160


class GrayDiffBoundaryRefiner:
    """按整条片的逐帧灰度差找边界真切点。"""

    def __init__(self, work_width: int = WORK_WIDTH) -> None:
        self.work_width = work_width
        # 同一实例、同一个文件只解码一次（一次检测会对每个区间边界各问一次）
        self._scores_cache: dict[tuple, list[float]] = {}

    def __call__(self, video: str, boundary_frame: int, radius: int,
                 fps) -> BoundaryPeak | None:
        """返回 boundary_frame±radius 内灰差最大的帧；帧不够/解不开返回 None。"""
        scores = self._scores(video)
        if not scores:
            return None
        first = max(int(boundary_frame) - int(radius), 1)
        last = min(int(boundary_frame) + int(radius), len(scores) - 1)
        if first > last:
            return None
        frame = max(range(first, last + 1),
                    key=lambda index: (scores[index], -abs(index - boundary_frame)))
        return BoundaryPeak(frame=frame, strength=round(scores[frame], 2))

    def _scores(self, video: str) -> list[float]:
        """整条片的逐帧灰差；scores[i] 是第 i 帧相对第 i-1 帧的差（第 0 帧为 0）。"""
        key = _cache_key(video)
        cached = self._scores_cache.get(key)
        if cached is not None:
            return cached

        scores: list[float] = [0.0]
        capture = cv2.VideoCapture(str(video))
        previous = None
        try:
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                gray = _small_gray(frame, self.work_width)
                if previous is not None:
                    scores.append(float(np.abs(gray - previous).mean()))
                previous = gray
        finally:
            capture.release()

        if len(scores) <= 1:
            return []
        self._scores_cache[key] = scores
        return scores


def _small_gray(frame, work_width: int) -> np.ndarray:
    height, width = frame.shape[:2]
    if work_width > 0 and width > work_width:
        frame = cv2.resize(frame, (work_width, max(int(round(height * work_width / width)), 2)))
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.int16)


def _cache_key(video: str) -> tuple:
    """文件换了（mtime/大小）就重新算。"""
    try:
        stat = os.stat(video)
        return (str(video), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return (str(video), 0, 0)
