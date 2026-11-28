"""动画曲线求值：三次贝塞尔缓动 + 关键帧取值。

纯数学 —— 跟 ASS、跟 ffmpeg 都没关系，所以能单独测。
参数口径见 `animation_presets.py`：`ease` 是 `[x1,y1,x2,y2]`，和 CSS 的
`cubic-bezier` 同一套数。
"""

from .animation_presets import TrackKey

#: 解 `x(s) = t` 的二分次数。24 次足够把误差压到 1e-7，且比牛顿法稳。
_SOLVE_STEPS = 24


def ease_progress(ease, progress: float) -> float:
    """把时间进度换算成缓动后的进度。

    `ease` 为空 = 匀速；否则是三次贝塞尔控制点。结果**可能超过 1**
    （控制点 y 大于 1 时表示"冲过头再回来"），调用方不要自己夹到 1。
    """
    if ease is None:
        return progress
    if progress <= 0.0:
        return 0.0
    if progress >= 1.0:
        return 1.0

    x1, y1, x2, y2 = ease
    local = _solve_axis(x1, x2, progress)
    return _axis_value(y1, y2, local)


def _solve_axis(x1: float, x2: float, target: float) -> float:
    """二分求 `s`，使 x(s) = target（x 单调递增，所以二分可靠）。"""
    low, high = 0.0, 1.0
    for _ in range(_SOLVE_STEPS):
        middle = (low + high) / 2
        if _axis_value(x1, x2, middle) < target:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _axis_value(control1: float, control2: float, s: float) -> float:
    """固定起点 0、终点 1 的一维贝塞尔。"""
    rest = 1.0 - s
    return 3.0 * rest * rest * s * control1 + 3.0 * rest * s * s * control2 + s * s * s


def sample_track(keys: tuple[TrackKey, ...], progress: float) -> float:
    """关键帧轨道在 `progress`（0~1）处的值。

    每一段用**段起点那个关键帧**的 ease（和预设表的约定一致）。
    """
    if progress <= keys[0].at:
        return keys[0].value
    if progress >= keys[-1].at:
        return keys[-1].value

    for before, after in zip(keys, keys[1:]):
        if progress <= after.at:
            span = after.at - before.at
            if span <= 0:
                return after.value
            eased = ease_progress(before.ease, (progress - before.at) / span)
            return before.value + (after.value - before.value) * eased
    return keys[-1].value


def sample_points(keys: tuple[TrackKey, ...], steps: int) -> list[tuple[float, float]]:
    """把一条轨道采成 `(进度, 值)` 点列（每个关键帧区间再细分 `steps` 段）。

    用来把曲线"压平"成多段线性 —— ASS 的 `\\t` 只会线性插值，只能这样逼近。
    首点取轨道第一帧，之后每个区间只追加区间末尾（不重复点，省标签）。
    """
    points: list[tuple[float, float]] = [(keys[0].at, keys[0].value)]
    for before, after in zip(keys, keys[1:]):
        for index in range(1, steps + 1):
            progress = before.at + (after.at - before.at) * index / steps
            points.append((progress, sample_track(keys, progress)))
    return points
