"""花字逐字动画：把入场预设的曲线翻成"每个字每一帧的变换"。

预览（前端 canvas）和出片（ffmpeg 表达式）都从这里取数字，避免两边各算一套、动画跑偏。
节奏沿用字幕动画那套（`animation_cells.cell_windows`）：整句预设想 = 所有字同一个窗口，
逐字预设 = 每个字按 spread 错开起步。

不支持的轨道：`clip`（花字是图画，做擦除等于裁图，剪映里花字也不叠擦除类动画）、
粒子（金粉/冰雪由文字层负责，花字图层不掺和）。遇到就忽略，不报错。
"""

from dataclasses import dataclass

from ..subtitle.animation_cells import cell_windows
from ..subtitle.animation_curve import sample_track

#: 预设里当"逐字淡入扫过"处理的粒子类预设（带贴图/粒子，剪映里就是一个个字显出来）
_SWEEP_SPREAD = 0.65


@dataclass(frozen=True)
class CharMotion:
    """一个字在某一帧的变换。dx/dy 是像素（move 轨道是字高倍数，这里已乘过）。"""

    alpha: float = 1.0
    scale: float = 1.0
    rotate: float = 0.0
    blur: float = 0.0
    dx: float = 0.0
    dy: float = 0.0


def motions(preset, text: str, frames: int, ink_height: float,
            line_start_frame: int = 0) -> list[list[tuple[int, CharMotion]]]:
    """每个字一串 `(相对整行起始的帧号, 变换)` 采样点（按帧采样，够平滑）。

    `preset` 为 None / frames<=0 / 没字 → 每个字一个静态点（不动）。
    返回长度 = 字数；整句预设时每个字拿到的曲线一样。
    """
    chars = list(text)
    if preset is None or frames <= 0 or not chars:
        return [[(0, CharMotion())] for _ in chars]

    windows = _windows_of(preset, chars, frames, line_start_frame)
    tilt = getattr(preset, "char_rotate", 0.0)
    result: list[list[tuple[int, CharMotion]]] = []
    for index, (char, start, anim_frames) in enumerate(windows):
        offset = 0.0
        if tilt and len(windows) > 1:
            offset = tilt * index / max(len(windows) - 1, 1)
        if getattr(preset, "char_reveal", False):
            result.append(_reveal(char, start, line_start_frame))
            continue
        samples = [
            (start - line_start_frame + frame,
             _motion_at(preset, frame / anim_frames, ink_height, offset))
            for frame in range(anim_frames + 1)
        ]
        result.append(samples)
    return result


def _windows_of(preset, chars: list[str], frames: int,
                line_start_frame: int) -> list[tuple[str, int, int]]:
    """逐字预设有自己的节奏；粒子扫过/整句预设则全部字共用同一个窗口。"""
    windows = cell_windows("".join(chars), line_start_frame, frames, preset)
    if len(windows) == len(chars):
        return windows
    head = windows[0] if windows else ("", line_start_frame, frames)
    if getattr(preset, "texture", None) is not None or getattr(preset, "particles", None):
        return _sweep_windows(chars, line_start_frame, frames)
    return [(char, head[1], head[2]) for char in chars]


def _sweep_windows(chars: list[str], start: int,
                   frames: int) -> list[tuple[str, int, int]]:
    """粒子扫光：每个字在粒子扫到它时出现（和 `animation_tags._sweep_events` 同口径）。"""
    fade = max(1, round(0.22 * frames))
    windows: list[tuple[str, int, int]] = []
    for index, char in enumerate(chars):
        ratio = (index + 0.5) / len(chars)
        appear = start + round(_SWEEP_SPREAD * frames * ratio) - fade // 2
        windows.append((char, max(start, appear), fade))
    return windows


def _reveal(char: str, start: int, line_start_frame: int) -> list[tuple[int, CharMotion]]:
    """打字机：到点直接出现（之前透明，之后保持）。"""
    relative = max(start - line_start_frame, 0)
    return [(0, CharMotion(alpha=0.0)), (relative, CharMotion(alpha=1.0))]


def _motion_at(preset, at: float, ink_height: float,
               rotate_offset: float = 0.0) -> CharMotion:
    """一个进度上的变换（缺省轨道 = 不动）。"""
    def value(track: str, default: float) -> float:
        keys = preset.tracks.get(track)
        return sample_track(keys, at) if keys else default

    return CharMotion(
        alpha=max(0.0, min(1.0, value("alpha", 1.0))),
        scale=max(0.0, value("scale", 1.0)),
        rotate=value("rotate", 0.0) + rotate_offset * (1.0 - at),
        blur=max(0.0, value("blur", 0.0)),
        dx=value("move_x", 0.0) * ink_height,
        dy=value("move_y", 0.0) * ink_height,
    )


def motion_at(samples: list[tuple[int, CharMotion]], frame: int) -> CharMotion:
    """取某帧的变换：落在两个采样点之间就线性插值（帧号是整数，通常直接命中）。"""
    if not samples:
        return CharMotion()
    if frame <= samples[0][0]:
        return samples[0][1]
    for index in range(1, len(samples)):
        frame_b, motion_b = samples[index]
        if frame < frame_b:
            frame_a, motion_a = samples[index - 1]
            span = frame_b - frame_a
            if span <= 0:
                return motion_b
            ratio = (frame - frame_a) / span
            return _blend(motion_a, motion_b, ratio)
        if frame == frame_b:
            return motion_b
    return samples[-1][1]


def _blend(a: CharMotion, b: CharMotion, ratio: float) -> CharMotion:
    def mix(left: float, right: float) -> float:
        return left + (right - left) * ratio

    return CharMotion(alpha=mix(a.alpha, b.alpha), scale=mix(a.scale, b.scale),
                      rotate=mix(a.rotate, b.rotate), blur=mix(a.blur, b.blur),
                      dx=mix(a.dx, b.dx), dy=mix(a.dy, b.dy))
