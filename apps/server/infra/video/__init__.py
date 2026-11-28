"""视频检测的具体实现。外面只 import 这里。"""

from .classify import MiMoShotClassifier, VisionUnavailable
from .shots import FINE_MIN_SHOT_FRAMES, FINE_THRESHOLD, PySceneShotDetector

__all__ = [
    "FINE_MIN_SHOT_FRAMES",
    "FINE_THRESHOLD",
    "MiMoShotClassifier",
    "PySceneShotDetector",
    "VisionUnavailable",
]
