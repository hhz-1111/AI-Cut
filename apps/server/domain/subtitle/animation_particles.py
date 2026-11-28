"""粒子 + 扫光（金粉 / 冰雪）：预设参数 → 一批 ASS 图形事件。

看了用户给的剪映慢放参考后确认：这两个动画不是"淡入 + 总掉粒子"，而是
**一团发光粒子从文字左边扫到右边，字被扫到的地方才露出来**，身后拖着碎屑。
所以这里有两样东西：

- `head_events`：扫光光头（一个大圆 + `\\blur`，`\\move` 从左到右）；
- `particle_events`：从光头位置喷出来的小粒子（`from_head`），往外/往下飘。

libass 播不了剪映的 PNG 序列帧，这些是矢量近似；位置用固定种子 LCG，预览和出片一致。
"""

from fractions import Fraction
import math

from .animation_cells import CellEvent, CellLayout
from .animation_presets import HeadSpec, ParticleSpec

#: 粒子最大条数。
MAX_PARTICLES = 200
#: 起手淡入 / 退场淡出的最长时长（毫秒）。
FADE_IN_MS = 180
FADE_OUT_MS = 240
#: 三层粒子的大小 / 下落 / 横向偏移系数。
LAYER_SIZE = (1.0, 0.66, 0.45)
LAYER_FALL = (1.0, 0.85, 0.7)
LAYER_SIDE = (0.0, 1.0, -1.0)


def head_events(layout: CellLayout, head: HeadSpec | None,
                frames: int, fps: Fraction) -> list[CellEvent]:
    """扫光光头：几团柔光（错开位置）+ 一个更亮的芯，从左扫到右，扫完淡出。

    剪映原版的光头是一团不规则的粒子云，不是一个规整圆；这里用几个错开的圆叠出来。
    """
    if head is None or frames <= 0:
        return []
    radius = max(4, round(layout.ink_height * head.size * 0.5))
    left = layout.center_x - layout.text_width / 2 - radius * 0.35
    right = layout.center_x + layout.text_width / 2 + radius * 0.35
    window_frames = max(1, round(head.window * frames))
    total_ms = max(1, round(window_frames * 1000 / float(fps)))
    fade_in = max(1, min(180, total_ms // 4))
    fade_out = max(1, round(0.12 * frames * 1000 / float(fps)))
    end = layout.start_frame + window_frames
    #: 一团不规则的光：几个错开的小圆叠出来（大圆会像月亮）
    puffs = ((0.0, 0.0, 0.62, head.blur, head.alpha),
             (0.5, 0.3, 0.45, head.blur, head.alpha + 30),
             (-0.45, 0.35, 0.42, head.blur, head.alpha + 30),
             (0.2, -0.45, 0.4, max(2, head.blur - 4), head.alpha + 40),
             (-0.25, -0.4, 0.38, max(2, head.blur - 4), head.alpha + 40),
             (0.62, -0.25, 0.32, max(2, head.blur - 8), head.alpha + 60),
             (-0.6, 0.1, 0.3, max(2, head.blur - 8), head.alpha + 60))
    events: list[CellEvent] = []
    for dx, dy, scale, blur, alpha in puffs:
        move = (f"\\an5\\move({round(left + dx * radius)},{round(layout.center_y + dy * radius)},"
                f"{round(right + dx * radius)},{round(layout.center_y + dy * radius)},"
                f"0,{total_ms})")
        tags = (f"{move}\\p1\\1c{head.color}\\bord0\\shad0\\blur{blur}"
                f"\\alpha&H{min(255, alpha):02X}&\\fad({fade_in},{fade_out})")
        events.append(CellEvent(_circle(max(3, round(radius * scale))),
                                layout.start_frame, end, tags=tags, raw=True, layer=0))
    white = (f"\\an5\\move({round(left)},{round(layout.center_y)},"
             f"{round(right)},{round(layout.center_y)},0,{total_ms})"
             f"\\p1\\1c&H00FFFFFF&\\bord0\\shad0\\blur{head.blur}"
             f"\\alpha&H{min(255, head.alpha + 20):02X}&"
             f"\\fad({fade_in},{fade_out})")
    events.append(CellEvent(_circle(max(3, round(radius * 0.55))),
                            layout.start_frame, end, tags=white, raw=True, layer=0))
    core = (f"\\an5\\move({round(left)},{round(layout.center_y)},"
            f"{round(right)},{round(layout.center_y)},0,{total_ms})"
            f"\\p1\\1c&H00FFFFFF&\\bord0\\shad0\\blur3\\alpha&H08&"
            f"\\fad({fade_in},{fade_out})")
    events.append(CellEvent(_circle(max(3, round(radius * 0.34))),
                            layout.start_frame, end, tags=core, raw=True, layer=0))
    events.extend(_sparkles(layout, head, radius, left, right, total_ms,
                            layout.start_frame, end, fade_in, fade_out))
    return events


def _sparkles(layout: CellLayout, head: HeadSpec, radius: float,
              left: float, right: float, total_ms: int, start: int, end: int,
              fade_in: int, fade_out: int) -> list[CellEvent]:
    """光头周围一圈小亮点：把"光滑的大圆"打碎成粒子云（原版就是颗粒感的）。"""
    rand = _Random(97)
    events: list[CellEvent] = []
    for _ in range(40):
        angle = rand.next() * 2 * 3.141592653589793
        dist = radius * (0.2 + rand.next() * 0.95)
        dx = math.cos(angle) * dist
        dy = math.sin(angle) * dist
        size = max(1, round(radius * 0.02 * (0.5 + rand.next())))
        color = "&H00FFFFFF&" if rand.next() < 0.35 else head.color
        alpha = int(20 + rand.next() * 80)
        move = (f"\\an5\\move({round(left + dx)},{round(layout.center_y + dy)},"
                f"{round(right + dx)},{round(layout.center_y + dy)},0,{total_ms})")
        tags = (f"{move}\\p1\\1c{color}\\bord0\\shad0\\blur0"
                f"\\alpha&H{alpha:02X}&\\fad({fade_in},{fade_out})")
        events.append(CellEvent(_shape("diamond", size), start, end,
                                tags=tags, raw=True, layer=2))
    return events


def particle_events(layout: CellLayout, spec: ParticleSpec,
                    frames: int, fps: Fraction,
                    head_window: float = 0.65) -> list[CellEvent]:
    """一行字 → 若干条粒子事件（图层 0）。"""
    count = max(0, min(spec.count, MAX_PARTICLES))
    if count <= 0 or frames <= 0:
        return []
    total_ms = max(1, round(frames * 1000 / float(fps)))
    layers = max(1, min(spec.layers, 3))
    events: list[CellEvent] = []
    for layer in range(layers):
        per_layer = count // layers + (1 if layer < count % layers else 0)
        rand = _Random(spec.seed + layer * 104729)
        for _ in range(per_layer):
            if spec.from_head:
                events.append(_head_particle(layer, layout, spec, frames,
                                             head_window, fps, rand))
            else:
                events.append(_free_particle(layer, layout, spec, frames,
                                             total_ms, fps, rand))
    return events


def _free_particle(layer: int, layout: CellLayout, spec: ParticleSpec,
                   frames: int, total_ms: int, fps: Fraction,
                   rand: "_Random") -> CellEvent:
    """不扫光的自由粒子：从字上方落下。"""
    factor, fall, side = LAYER_SIZE[layer], LAYER_FALL[layer], LAYER_SIDE[layer]
    size = max(2, round(layout.ink_height * spec.size * factor))
    spread = layout.text_width * spec.drift * 0.5 + layout.ink_height * 0.4
    x0 = layout.center_x + (rand.next() - 0.5) * 2 * spread
    x1 = x0 + side * layout.ink_height * 0.7 + (rand.next() - 0.5) * layout.ink_height * 0.4
    y0 = layout.center_y - layout.ink_height * (0.8 + rand.next() * 0.6)
    y1 = y0 + layout.ink_height * spec.fall * fall * (0.85 + rand.next() * 0.3)
    start = layout.start_frame + round(rand.next() * 0.45 * frames)
    duration_ms = max(120, total_ms - round((start - layout.start_frame) * 1000 / frames))
    duration_frames = max(1, round(duration_ms * float(fps) / 1000))
    return _event(layout, spec, fps, size, x0, y0, x1, y1, start, duration_frames)


def _head_particle(layer: int, layout: CellLayout, spec: ParticleSpec,
                   frames: int, head_window: float, fps: Fraction,
                   rand: "_Random") -> CellEvent:
    """从光头位置喷出来的粒子：光头扫到哪儿，哪儿就冒碎屑。"""
    factor, fall, side = LAYER_SIZE[layer], LAYER_FALL[layer], LAYER_SIDE[layer]
    size = max(2, round(layout.ink_height * spec.size * factor))
    window_frames = max(1, round(head_window * frames))
    spawn = rand.next() * window_frames
    ratio = spawn / window_frames
    left = layout.center_x - layout.text_width / 2
    head_x = left + layout.text_width * ratio
    x0 = (head_x + side * layout.ink_height * 0.45 + spec.trail * layout.ink_height
          + (rand.next() - 0.5) * layout.ink_height * 0.9)
    y0 = layout.center_y + (rand.next() - 0.5) * layout.ink_height * 1.1
    x1 = x0 + (side * 0.5 + (rand.next() - 0.5)) * layout.ink_height * 0.6
    y1 = y0 + layout.ink_height * spec.fall * fall * (0.15 + rand.next() * 0.6)
    start = layout.start_frame + round(spawn)
    duration_frames = max(1, frames - round(spawn))
    return _event(layout, spec, fps, size, x0, y0, x1, y1, start, duration_frames)


def _event(layout: CellLayout, spec: ParticleSpec, fps: Fraction, size: int,
           x0: float, y0: float, x1: float, y1: float,
           start_frame: int, duration_frames: int) -> CellEvent:
    end_frame = start_frame + duration_frames
    total_ms = max(1, round(duration_frames * 1000 / float(fps)))
    fade_in = min(FADE_IN_MS, total_ms // 3)
    fade_out = min(FADE_OUT_MS, total_ms // 3)
    tags = (f"\\an5\\move({round(x0)},{round(y0)},{round(x1)},{round(y1)},"
            f"0,{total_ms})"
            f"\\p1\\1c{spec.color}\\bord0\\shad0\\blur{spec.blur}"
            f"\\fad({fade_in},{fade_out})")
    return CellEvent(_shape(spec.shape, size), start_frame, end_frame,
                     tags=tags, raw=True, layer=2)


def _shape(shape: str, size: int) -> str:
    """粒子形状：菱形（金粉）或四角星（雪花）。

    形状必须是**有面积的闭合多边形**：最早雪花用几根线画，libass 填充零面积 → 看不见。
    """
    if shape == "star":
        inner = max(1, round(size * 0.35))
        points = ((-size, 0), (-inner, -inner), (0, -size), (inner, -inner),
                  (size, 0), (inner, inner), (0, size), (-inner, inner))
        return " ".join(f"{'m' if index == 0 else 'l'} {x} {y}"
                        for index, (x, y) in enumerate(points))
    return f"m 0 -{size} l {size} 0 0 {size} -{size} 0"


def _circle(radius: int) -> str:
    """圆（4 段三次贝塞尔）—— 扫光光头用。"""
    k = max(1, round(radius * 0.5523))
    return (f"m -{radius} 0 b -{radius} -{k} -{k} -{radius} 0 -{radius} "
            f"b {k} -{radius} {radius} -{k} {radius} 0 "
            f"b {radius} {k} {k} {radius} 0 {radius} "
            f"b -{k} {radius} -{radius} {k} -{radius} 0")


class _Random:
    """固定种子的 LCG：跨平台/跨运行结果一样，预览能对上。"""

    def __init__(self, seed: int):
        self._state = seed & 0xFFFFFFFF

    def next(self) -> float:
        self._state = (1664525 * self._state + 1013904223) & 0xFFFFFFFF
        return self._state / 0x100000000