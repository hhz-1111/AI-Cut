"""边界找峰器（infra）：不碰真视频，喂一堆灰差分值验证"取哪个峰"。

真正的整条片解码在调用时才发生；这里把 _scores 换掉，只测选择逻辑。
"""

from server.domain.video.boundaries import BoundaryPeak
from server.infra.video.boundary import GrayDiffBoundaryRefiner

# scores[i] = 第 i 帧相对上一帧的灰度差；第 0 帧固定 0
SCORES = [0.0, 50.0, 1.0, 2.0, 3.0, 90.0, 1.0, 1.0]
FPS = 30


def refiner_with(scores: list[float]) -> GrayDiffBoundaryRefiner:
    refiner = GrayDiffBoundaryRefiner()
    refiner._scores = lambda video: scores
    return refiner


def test_峰就在边界上():
    refiner = refiner_with(SCORES)

    peak = refiner("v.mp4", 5, 2, FPS)

    assert peak == BoundaryPeak(frame=5, strength=90.0)


def test_峰在边界前一帧():
    refiner = refiner_with(SCORES)

    peak = refiner("v.mp4", 4, 2, FPS)

    assert peak == BoundaryPeak(frame=5, strength=90.0)


def test_只在自己这侧找_半径外的峰不看():
    refiner = refiner_with(SCORES)

    peak = refiner("v.mp4", 2, 2, FPS)

    assert peak == BoundaryPeak(frame=1, strength=50.0)


def test_边界在片头也算得了():
    refiner = refiner_with(SCORES)

    peak = refiner("v.mp4", 0, 3, FPS)

    assert peak is not None
    assert 1 <= peak.frame <= 3


def test_解不开帧返回None():
    refiner = refiner_with([])

    assert refiner("v.mp4", 30, 3, FPS) is None


def test_边界超出片长返回None():
    refiner = refiner_with(SCORES)

    assert refiner("v.mp4", 100, 3, FPS) is None
