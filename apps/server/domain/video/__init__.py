"""空镜检测的对外出口。外面只 import 这里。"""

from .brolls import (
    CONFIDENT,
    UNSURE,
    BrollInterval,
    DetectionConfig,
    Shot,
    ShotDetector,
    VerdictProvider,
    detect_brolls,
)
from .detector import (
    KIND_ACTION,
    KIND_OTHER,
    KIND_TALKING,
    KEEP_KINDS,
    DetectionLayout,
    DetectionResult,
    ShotClassifier,
    detect_broll_segments,
    detect_layout,
    finish_detection,
)

__all__ = [
    "BrollInterval",
    "CONFIDENT",
    "DetectionConfig",
    "DetectionLayout",
    "DetectionResult",
    "KEEP_KINDS",
    "KIND_ACTION",
    "KIND_OTHER",
    "KIND_TALKING",
    "Shot",
    "ShotClassifier",
    "ShotDetector",
    "UNSURE",
    "VerdictProvider",
    "detect_broll_segments",
    "detect_layout",
    "detect_brolls",
    "finish_detection",
]
