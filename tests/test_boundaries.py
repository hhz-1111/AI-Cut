"""区间外边界复核：边界差一帧才挪，没峰不硬挪。

用户 2026-11-14 的决定：外边界默认一帧不动，空镜要精确覆盖原片空镜。
这里测的是"什么时候允许挪"——挪错了就会盖到口播或者漏掉空镜。
"""

from server.domain.video.boundaries import BoundaryPeak, refine_boundaries
from server.domain.video.brolls import BrollInterval, DetectionConfig

FPS = 30


def interval(start: int = 100, end: int = 200) -> BrollInterval:
    return BrollInterval(start_frame=start, end_frame=end, confidence=0.9,
                         shots=1, reasons=["演示"])


def spans(intervals) -> list[tuple[int, int]]:
    return [(item.start_frame, item.end_frame) for item in intervals]


class Peaks:
    """按帧号返回预设的峰；没配的帧返回 None（没有切点）。"""

    def __init__(self, peaks: dict[int, float]) -> None:
        self.peaks = peaks
        self.calls: list[tuple[int, int]] = []

    def __call__(self, video, boundary, radius, fps):
        self.calls.append((boundary, radius))
        strength = self.peaks.get(boundary)
        return None if strength is None else BoundaryPeak(frame=boundary, strength=strength)


class Offset:
    """每个边界都返回 boundary+offset 的峰。"""

    def __init__(self, offset: int, strength: float = 90.0) -> None:
        self.offset = offset
        self.strength = strength

    def __call__(self, video, boundary, radius, fps):
        return BoundaryPeak(frame=boundary + self.offset, strength=self.strength)


class Broken:
    def __call__(self, video, boundary, radius, fps):
        raise RuntimeError("解不开帧")


def test_峰就在边界上_一帧不动():
    refiner = Peaks({100: 90.0, 200: 90.0})

    refined, warnings = refine_boundaries("v.mp4", [interval()], FPS, refiner)

    assert spans(refined) == [(100, 200)]
    assert warnings == ()
    assert refiner.calls == [(100, 3), (200, 3)]


def test_边界差一帧就挪过去并提醒():
    refined, warnings = refine_boundaries("v.mp4", [interval()], FPS, Offset(1))

    assert spans(refined) == [(101, 201)]
    assert warnings == ("边界复核：2 处边界按画面差微调（最多 3 帧）",)


def test_峰比帧门槛弱就不挪():
    """画面在动（手持/动作）但没到硬切的程度：不能凭这个挪边界。"""
    refined, warnings = refine_boundaries(
        "v.mp4", [interval()], FPS, Offset(1, strength=8.0))

    assert spans(refined) == [(100, 200)]
    assert warnings == ()


def test_没有任何峰就不挪():
    refined, warnings = refine_boundaries(
        "v.mp4", [interval()], FPS, Peaks({}))

    assert spans(refined) == [(100, 200)]
    assert warnings == ()


def test_超出半径的峰不采用():
    """refiner 给回来的帧离边界太远（数据不可信/别处有切点），不挪。"""
    refined, warnings = refine_boundaries(
        "v.mp4", [interval()], FPS, Offset(9))

    assert spans(refined) == [(100, 200)]
    assert warnings == ()


def test_半径可以外置成0_直接跳过复核():
    refiner = Peaks({100: 90.0})
    refined, warnings = refine_boundaries(
        "v.mp4", [interval()], FPS, refiner,
        DetectionConfig(boundary_radius_frames=0))

    assert spans(refined) == [(100, 200)]
    assert warnings == ()
    assert refiner.calls == [], "半径 0 = 不复核，不该再去读帧"


def test_门槛可以外置():
    refined, _ = refine_boundaries(
        "v.mp4", [interval()], FPS, Offset(1, strength=8.0),
        DetectionConfig(boundary_min_peak=5.0))

    assert spans(refined) == [(101, 201)]


def test_找峰器报错_保持原边界不炸():
    """复核只是纠错；读不了帧不能把整条检测搞挂。"""
    refined, warnings = refine_boundaries("v.mp4", [interval()], FPS, Broken())

    assert spans(refined) == [(100, 200)]
    assert warnings == ()


def test_没有区间就原样返回():
    refined, warnings = refine_boundaries("v.mp4", [], FPS, Peaks({}))

    assert refined == []
    assert warnings == ()
