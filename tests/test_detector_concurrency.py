"""检测编排的并发与兜底：4 路并发判镜头，结果顺序不能乱，失败按保留算。"""

import threading
import time

import pytest

from server.domain.video import KIND_ACTION, KIND_TALKING, Shot, detect_broll_segments
from server.domain.video.brolls import ShotVerdict
from server.domain.video.detector import KEEP_ON_FAILURE_SCENE

FPS = 30
START = 300

TALKING = ShotVerdict(kind=KIND_TALKING, scene="画面",
                      evidence={"person": True, "facing_camera": True,
                                "mouth_moving": True, "body_moving": False,
                                "demo_scene": False, "talk_to_camera": True,
                                "full_body": False, "watermark": False})
ACTION = ShotVerdict(kind=KIND_ACTION, scene="画面",
                     evidence={"person": True, "facing_camera": False,
                               "mouth_moving": False, "body_moving": True,
                               "demo_scene": True, "talk_to_camera": False,
                               "full_body": True, "watermark": False})


def shots_of(*spans):
    return lambda video, start, end, fps: [Shot(a, b) for a, b in spans]


def shot_index(shot: Shot) -> int:
    return (shot.start_frame - START) // 90


class Concurrency:
    """数有几路同时在跑。"""

    def __init__(self) -> None:
        self.active = 0
        self.peak = 0
        self.lock = threading.Lock()

    def enter(self) -> None:
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)

    def leave(self) -> None:
        with self.lock:
            self.active -= 1


def test_四个镜头确实是同时在问模型():
    tracker = Concurrency()

    def classify(video, shot, fps):
        tracker.enter()
        time.sleep(0.05)
        tracker.leave()
        return TALKING

    detect_broll_segments("v.mp4", 900, FPS,
                          shots_of((300, 390), (390, 480), (480, 570), (570, 660)),
                          classify)

    assert tracker.peak >= 2, "串行执行的话峰值只有 1"


def test_并发判但结果仍按镜头顺序():
    """故意让前面的镜头最慢：要是不按位置回填，类别顺序就颠倒了。"""
    verdicts = [ACTION, TALKING, ACTION, TALKING]
    spans = [(300, 390), (390, 480), (480, 570), (570, 660)]

    def classify(video, shot, fps):
        index = shot_index(shot)
        time.sleep(0.02 * (len(spans) - index))
        verdict = verdicts[index]
        return ShotVerdict(kind=verdict.kind, scene=f"画面{index}",
                           evidence=dict(verdict.evidence))

    result = detect_broll_segments("v.mp4", 900, FPS,
                                   shots_of(*spans), classify)

    assert result.kinds == tuple(item.kind for item in verdicts)
    assert result.scenes == ("画面0", "画面1", "画面2", "画面3")


def test_进度按算完的个数逐次回调():
    seen: list[tuple[int, int]] = []

    def classify(video, shot, fps):
        time.sleep(0.01)
        return TALKING

    detect_broll_segments("v.mp4", 900, FPS,
                          shots_of((300, 390), (390, 480), (480, 570)),
                          classify, on_shot=lambda done, total: seen.append((done, total)))

    assert seen == [(1, 3), (2, 3), (3, 3)]


def test_分类报错要往上抛():
    def boom(video, shot, fps):
        raise RuntimeError("模型挂了")

    with pytest.raises(RuntimeError):
        detect_broll_segments("v.mp4", 900, FPS,
                              shots_of((300, 390), (390, 480)), boom)


def test_没判稳的镜头按保留算_并提醒用户():
    def unsteady(video, shot, fps):
        return ShotVerdict(kind=KIND_TALKING, scene=KEEP_ON_FAILURE_SCENE)

    result = detect_broll_segments("v.mp4", 900, FPS,
                                   shots_of((300, 600)), unsteady)

    assert result.replaceable == []
    assert result.warnings == ("有 1 个镜头模型没判稳，已按保留处理（没有换）",)


def test_判得稳就不提醒():
    result = detect_broll_segments("v.mp4", 900, FPS,
                                   shots_of((300, 600)),
                                   lambda video, shot, fps: ACTION)

    assert result.warnings == ()
