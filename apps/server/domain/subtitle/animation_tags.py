"""动画预设 → ASS 事件（含逐字拆分、粒子）。

输入是"这一行落在哪几帧、最终在哪、字多大"，输出是一串 `CellEvent`。
一条 `CellEvent` 就是一条要写进 ASS 的 Dialogue（位置 + 动画标签）。
真正拼 Dialogue 行、上样式是 `ass_writer` 的事；"曲线 → 标签串"在
`animation_tag_draw`，这里只管**事件怎么编排**。

实测过的坑：
  · ASS 的 `\\t` 只做线性插值（libass 不认任意缓动）→ 用多段 `\\t` 逼近贝塞尔；
  · `\\move` 只能一次直线运动，多段路径要拆成首尾相接的几条事件。而且路径也得
    **按帧采样再抽稀** —— 只拿关键帧时刻连线会把配置里的 ease 丢成匀速
    （审计 §2.1：向上滑动中段差 19px）；
  · `\\clip` 能被 `\\t` 动画（实测），所以擦除不用逐字建事件；
  · ASS 时间只有厘秒精度 → 帧→厘秒四舍五入，一行内累积误差 < 2ms；
  · 逐字窗口的取整会多出 1 帧（审计 §2.5）→ 窗口按本行剩余帧数夹住，
    事件结束再统一夹到行尾。
"""

from dataclasses import dataclass
from fractions import Fraction

from .animation_cells import CellEvent, CellLayout, cell_windows, char_centers, make_layout
from .animation_curve import sample_track
from .animation_particles import head_events, particle_events
from .animation_presets import AnimationPreset
from .animation_tag_draw import ms_of, tags_between

#: 移动路径最多拆几段（抽稀后的上限）。再多事件数线性长，观感也看不出差别。
MAX_MOVE_SEGMENTS = 8
#: 移动路径抽稀的误差上限（像素）。2px 和 ASS 坐标取整同量级，肉眼看不出来。
MOVE_RDP_TOL = 2.0

__all__ = [
    "CellEvent", "CellLayout", "build_events", "char_centers", "make_layout",
]


@dataclass(frozen=True)
class _Cell:
    """一个"动起来的最小单位"：整句，或一个字。"""

    text: str
    start_frame: int
    anim_frames: int
    center_x: float
    #: 冰雪飘动用：这个字自己的初始倾斜角（度），随时间回正
    rotate_offset: float = 0.0
    #: 这个字在整条字幕里的字符下标（逐字高亮/选字花字按它查区间）
    char_start: int = 0


def build_events(layout: CellLayout, preset: AnimationPreset,
                 frames: int, fps: Fraction) -> list[CellEvent]:
    """把一次入场动画展开成若干条事件。

    `frames` 是这次动画的**总时长**（帧，已经过 `fit_to_line` 夹过）。
    逐字预设会按每个字自己的时间窗各生成事件，再补一条"动画结束后保持不动"。
    打字机（`char_reveal`）特殊：每个字到点直接出现，没有淡入/擦除。
    有粒子的预设（金粉飘落 / 冰雪飘动）额外补一批粒子事件（图层 0，垫在字下面）。
    """
    if frames <= 0 or layout.frame_count <= 0:
        return []
    if preset.texture is not None:
        # 有剪映粒子贴图：字幕跟着粒子扫过的位置一个字一个字淡入（不是硬裁）
        events = _sweep_events(layout, preset, frames, fps)
    elif preset.char_reveal:
        events = _reveal_events(layout, frames)
    else:
        events = _text_events(layout, preset, frames, fps)
    # 有剪映粒子贴图的（金粉/冰雪）：粒子由渲染层的 overlay 负责，ASS 只留文字
    if preset.particles is not None and preset.texture is None:
        head_window = preset.head.window if preset.head is not None else 0.65
        events = events + particle_events(layout, preset.particles, frames,
                                          fps, head_window)
    if preset.head is not None and preset.texture is None:
        events = events + head_events(layout, preset.head, frames, fps)
    return [event for event in events if event.end_frame > event.start_frame]


def _text_events(layout: CellLayout, preset: AnimationPreset,
                 frames: int, fps: Fraction) -> list[CellEvent]:
    events: list[CellEvent] = []
    for cell in _cells_of(layout, preset, frames):
        events.extend(_animated_events(cell, preset, layout, fps))
        events.append(_hold_event(cell, layout, fps))
    if preset.glow is not None:
        events = events + [_glow_event(event, preset) for event in events]
    return events


def _glow_event(event: CellEvent, preset: AnimationPreset) -> CellEvent:
    """文字后面再画一层金色模糊的字（近似剪映的 deep glow）。"""
    glow = preset.glow
    tags = (f"\\1c{glow.color}\\3c{glow.color}\\bord{glow.border}\\shad0"
            f"\\blur{glow.blur}" + event.tags)
    return CellEvent(event.text, event.start_frame, event.end_frame, tags=tags,
                     pos=event.pos, move=event.move, layer=0,
                     char_start=event.char_start)


def _sweep_events(layout: CellLayout, preset: AnimationPreset,
                  frames: int, fps: Fraction) -> list[CellEvent]:
    """粒子扫光预设：每个字在粒子扫到它时**淡入**（不是硬裁掉一半字）。

    剪映原版是粒子纹理当遮罩，字的边缘是柔的；`\\clip` 会把字从中间生切开，
    所以这里改成逐字 `\\alpha` 渐变，和参考视频里"字从雾里慢慢显出来"一致。
    """
    chars = list(layout.text)
    if not chars:
        return []
    centers = layout.char_centers or (layout.center_x,)
    window = preset.head.window if preset.head is not None else 0.65
    fade = getattr(preset.texture, "fade", 0.22) if preset.texture else 0.22
    fade_frames = max(1, round(fade * frames))
    fade_ms = ms_of(fade_frames, fps)
    blur = getattr(preset.texture, "text_blur", 0.0) if preset.texture else 0.0
    events: list[CellEvent] = []
    for index, char in enumerate(chars):
        ratio = (index + 0.5) / len(chars)
        appear = layout.start_frame + round(window * frames * ratio) - fade_frames // 2
        start = max(layout.start_frame, min(appear, layout.end_frame - 1))
        if blur > 0:
            # 冰雪：字从雾里化出来——先糊着、再慢慢清晰（比淡入更慢，参考视频要糊一会儿）
            blur_ms = ms_of(max(1, round(fade * 2.5 * frames)), fps)
            tags = (f"\\blur{blur:g}\\alpha&HFF&"
                    f"\\t(0,{blur_ms},\\blur0\\alpha&H00&)")
        else:
            tags = f"\\alpha&HFF&\\t(0,{fade_ms},\\alpha&H00&)"
        events.append(CellEvent(char, start, layout.end_frame, tags=tags,
                                pos=(centers[index], layout.center_y),
                                char_start=layout.text_offset + index))
    if preset.glow is not None:
        events = events + [_glow_of_sweep(event, preset) for event in events]
    return [event for event in events if event.end_frame > event.start_frame]


def _glow_of_sweep(event: CellEvent, preset: AnimationPreset) -> CellEvent:
    """字后面垫一层模糊微光：参考视频里字一出现就带光晕，不是干巴巴的白字。"""
    glow = preset.glow
    tags = (f"\\1c{glow.color}\\3c{glow.color}\\bord{glow.border}\\shad0"
            f"\\blur{glow.blur}" + event.tags)
    return CellEvent(event.text, event.start_frame, event.end_frame, tags=tags,
                     pos=event.pos, layer=0, char_start=event.char_start)


def _reveal_events(layout: CellLayout, frames: int) -> list[CellEvent]:
    """打字机：第 i 个字在 `i/count * 总帧数` 处直接出现，一直留到本行结束。"""
    chars = list(layout.text)
    if not chars:
        return []
    centers = layout.char_centers or (layout.center_x,)
    events: list[CellEvent] = []
    for index, char in enumerate(chars):
        start = layout.start_frame + round(index * frames / len(chars))
        events.append(CellEvent(char, start, layout.end_frame,
                                pos=(centers[index], layout.center_y),
                                char_start=layout.text_offset + index))
    return [event for event in events if event.end_frame > event.start_frame]


def _cells_of(layout: CellLayout, preset: AnimationPreset, frames: int) -> list[_Cell]:
    """整句动画 = 一个 cell；逐字动画 = 每个字一个 cell（起步时间错开）。"""
    windows = cell_windows(layout.text, layout.start_frame, frames, preset,
                           line_frames=layout.frame_count)
    if len(windows) <= 1:
        return [_Cell(layout.text, layout.start_frame, max(frames, 1),
                      layout.center_x, char_start=layout.text_offset)]
    cells: list[_Cell] = []
    for index, (char, start, anim_frames) in enumerate(windows):
        # 冰雪飘动：每个字从自己的倾斜角（0~char_rotate）回正
        tilt = preset.char_rotate * (index / max(len(windows) - 1, 1))
        cells.append(_Cell(char, start, anim_frames,
                           (layout.char_centers or (layout.center_x,))[index],
                           tilt, char_start=layout.text_offset + index))
    return cells


def _animated_events(cell: _Cell, preset: AnimationPreset,
                     layout: CellLayout, fps: Fraction) -> list[CellEvent]:
    """一个 cell 的动画部分：没有位移就一条事件，有位移就按路径拆几条。"""
    path = _move_path(cell, preset, layout)
    if path is None:
        tags = tags_between(preset, 0.0, 1.0, cell, layout, fps)
        end = min(cell.start_frame + cell.anim_frames, layout.end_frame)
        return [CellEvent(cell.text, cell.start_frame, end, tags=tags,
                          pos=(cell.center_x, layout.center_y),
                          char_start=cell.char_start)]
    return [_move_event(cell, preset, layout, fps, segment) for segment in path]


def _move_path(cell: _Cell, preset: AnimationPreset,
               layout: CellLayout) -> list[tuple] | None:
    """把 move_x/move_y 合成一条绝对坐标路径，返回若干段首尾相接的折线。

    先按**整帧**取曲线上的点（ASS 只在整帧可见，按关键帧时刻连线会把 ease 丢掉），
    再用 RDP 抽稀到 MAX_MOVE_SEGMENTS 段以内，误差上限 MOVE_RDP_TOL 像素。
    返回 [(at0, x0, y0, at1, x1, y1), ...]（坐标画布像素、at 是 0~1）。
    """
    if "move_x" not in preset.tracks and "move_y" not in preset.tracks:
        return None
    frames = max(cell.anim_frames, 1)
    points = _simplify(_frame_points(cell, preset, layout, frames),
                       MOVE_RDP_TOL, MAX_MOVE_SEGMENTS)
    return [(points[index][0] / frames, points[index][1], points[index][2],
             points[index + 1][0] / frames, points[index + 1][1],
             points[index + 1][2]) for index in range(len(points) - 1)]


def _frame_points(cell: _Cell, preset: AnimationPreset, layout: CellLayout,
                  frames: int) -> list[tuple[int, float, float]]:
    """整帧采样的绝对坐标：[(帧号, x, y)]。缺的轨道按 0 位移算。"""
    points: list[tuple[int, float, float]] = []
    for frame in range(frames + 1):
        at = frame / frames
        x = cell.center_x + _offset(preset, "move_x", at) * layout.ink_height
        y = layout.center_y + _offset(preset, "move_y", at) * layout.ink_height
        points.append((frame, x, y))
    return points


def _simplify(points, tol: float, limit: int):
    """RDP 抽稀；段数超上限就逐步放宽误差（宁可误差大一点，也别让事件爆炸）。"""
    picked = _rdp(points, tol)
    while len(picked) - 1 > limit and tol < 64.0:
        tol *= 1.5
        picked = _rdp(points, tol)
    return picked


def _rdp(points, tol: float):
    """Ramer–Douglas–Peucker：反复挑"离弦最远的点"，误差在 tol 内就只要两端。

    距离按画布像素算（x、y 同单位），不拿 at 当横轴 —— 否则时间轴和像素混在
    一起，容差没法定。
    """
    if len(points) <= 2:
        return points
    start, end = points[0], points[-1]
    span = end[0] - start[0]
    worst, worst_at = -1.0, 0
    for index in range(1, len(points) - 1):
        ratio = 0.0 if span <= 0 else (points[index][0] - start[0]) / span
        dx = points[index][1] - (start[1] + (end[1] - start[1]) * ratio)
        dy = points[index][2] - (start[2] + (end[2] - start[2]) * ratio)
        distance = (dx * dx + dy * dy) ** 0.5
        if distance > worst:
            worst, worst_at = distance, index
    if worst <= tol:
        return [start, end]
    left = _rdp(points[:worst_at + 1], tol)
    right = _rdp(points[worst_at:], tol)
    return left[:-1] + right


def _offset(preset: AnimationPreset, track: str, at: float) -> float:
    keys = preset.tracks.get(track)
    return sample_track(keys, at) if keys else 0.0


def _move_event(cell: _Cell, preset: AnimationPreset, layout: CellLayout,
                fps: Fraction, segment: tuple) -> CellEvent:
    at0, x0, y0, at1, x1, y1 = segment
    start = min(cell.start_frame + round(at0 * cell.anim_frames),
                layout.end_frame - 1)
    end = cell.start_frame + round(at1 * cell.anim_frames)
    end = min(max(end, start + 1), layout.end_frame)
    duration = max(1, ms_of(end - start, fps))
    tags = tags_between(preset, at0, at1, cell, layout, fps)
    return CellEvent(cell.text, start, end, tags=tags,
                     move=(x0, y0, x1, y1, 0, duration),
                     char_start=cell.char_start)


def _hold_event(cell: _Cell, layout: CellLayout, fps: Fraction) -> CellEvent:
    """动画播完后保持不动的那一段。"""
    start = min(cell.start_frame + cell.anim_frames, layout.end_frame)
    return CellEvent(text=cell.text, start_frame=start, end_frame=layout.end_frame,
                     pos=(cell.center_x, layout.center_y),
                     char_start=cell.char_start)
