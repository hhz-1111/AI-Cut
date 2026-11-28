"""曲线 → ASS 标签串（`\\t` / `\\clip` / `\\alpha` / `\\fscx`…）。

为什么单独一个文件：`animation_tags` 要管"一行拆成哪些事件、每段起止在哪"，
再把"曲线怎么采、标签怎么写"塞进去就过 300 行红线（拆之前 335 行，AGENTS §2.2）。
这里只做纯字符串，不碰事件编排和逐字拆分。

两条实测结论（审计报告 §2.4/§2.2，`workspace/reports/anim_presets_audit.md`）：
  · ASS 的 `\\t` 只在**整帧**可见。带缓动的轨道按 `at` 均匀采样时，采样点换算成帧
    之后值取错了帧（缩小 II 中段差到 0.155 倍），所以这里改成**逐帧采样**；
    逐帧之后误差只剩百分比取整（≤0.005 倍）。
  · 擦除的 clip 盒如果比字框大一截，扫过空白的那段就是空转。盒高按真字框
    （约 1.107×墨迹高）取 1.12，再留一点描边余量，前后空转从 20% 降到 4%。
"""

from .animation_curve import sample_track
from .text_width import text_width_px

#: 缓动区间烘成折线时切几段。只在"动画太长、不适合逐帧采"时兜底用。
EASE_STEPS = 10
#: 关键帧超过这个数（弹簧那种阻尼曲线）也走逐帧采样。
DENSE_KEY_COUNT = 8
#: 动画超过这么多帧就不逐帧采了：标签会按帧数线性增长，长动画不划算。
MAX_FRAME_SCAN = 120
#: 参与 `\\t` 动画的轨道（位置类走 `\\move`，不在这里）。
TAG_TRACKS = ("alpha", "scale", "blur", "clip", "rotate")
#: 擦除框的描边余量（占墨迹高的比例）。0.04 在 720p 约 2.2px，够盖住描边。
CLIP_PAD_RATIO = 0.04
#: 擦除框高占墨迹高的比例。真字框约 1.107×墨迹高（审计实测 62/56）。
CLIP_HEIGHT_RATIO = 1.12


def ms_of(frames: int, fps) -> int:
    """帧数 → 毫秒。

    **`\\t` 和 `\\move` 的时间单位是毫秒**，而 Dialogue 起止时间是厘秒 ——
    两个不一样，写错的话动画会快 10 倍（踩过：整段淡入变成硬切）。
    """
    return max(0, round(frames * 1000 / float(fps)))


def tags_between(preset, at0: float, at1: float, cell, layout, fps) -> str:
    """区间 [at0, at1] 内的动画标签：先写初值，再串多段 `\\t` 逼近曲线。"""
    head: list[str] = []
    steps: list[str] = []
    for track in TAG_TRACKS:
        keys = preset.tracks.get(track)
        if not keys:
            continue
        points = _samples(keys, at0, at1, cell.anim_frames)
        tag = _tag_of(track, points[0][1], preset, cell, layout, points[0][0])
        head.append(tag)
        for index in range(len(points) - 1):
            from_ms = ms_of(round((points[index][0] - at0) * cell.anim_frames), fps)
            to_ms = ms_of(round((points[index + 1][0] - at0) * cell.anim_frames), fps)
            if to_ms <= from_ms:
                continue
            next_tag = _tag_of(track, points[index + 1][1], preset, cell, layout,
                               points[index + 1][0])
            if next_tag == tag:
                continue
            steps.append(f"\\t({from_ms},{to_ms},{next_tag})")
            tag = next_tag
    return "".join(head + steps)


def _samples(keys, at0: float, at1: float, anim_frames: int) -> list[tuple[float, float]]:
    """区间内的采样点。

    带缓动（或关键帧很多）的轨道逐帧采样，值取"该帧进度"上的曲线 —— 这样
    `\\t` 到帧时用的就是这一帧的真实值；其余轨道只采两端 + 关键帧 + 缓动细分。
    """
    points = [(at0, sample_track(keys, at0))]
    if _frame_scan(keys, anim_frames):
        for frame in range(1, anim_frames):
            at = round(frame / anim_frames, 6)
            if at0 < at < at1:
                points.append((at, sample_track(keys, at)))
    else:
        for index, key in enumerate(keys):
            if at0 < key.at < at1:
                points.append((key.at, key.value))
            if index + 1 >= len(keys) or key.ease is None:
                continue
            after = keys[index + 1]
            for step in range(1, EASE_STEPS + 1):
                at = key.at + (after.at - key.at) * step / EASE_STEPS
                if at0 < at < at1:
                    points.append((at, sample_track(keys, at)))
    points.append((at1, sample_track(keys, at1)))
    return sorted(set(points))


def _frame_scan(keys, anim_frames: int) -> bool:
    """这条轨道要不要逐帧采样。

    弹簧那种多关键帧曲线本来就要逐帧（按 at 采会把过冲采丢）；带缓动的曲线同理：
    `\\t` 只在整帧可见，不逐帧采就会像缩小 II 那样中段差 10%。
    """
    if anim_frames <= 1 or anim_frames > MAX_FRAME_SCAN:
        return False
    return len(keys) > DENSE_KEY_COUNT or any(key.ease is not None for key in keys)


def _tag_of(track: str, value: float, preset, cell, layout, at: float = 0.0) -> str:
    """一条轨道在某个值上的 ASS 标签。"""
    if track == "alpha":
        alpha = max(0, min(255, round((1.0 - value) * 255)))
        return f"\\alpha&H{alpha:02X}&"
    if track == "scale":
        scale = max(0.0, value) * 100.0
        scale_x = scale * layout.width_scale
        return f"\\fscx{round(scale_x)}\\fscy{round(scale)}"
    if track == "blur":
        return f"\\blur{max(0, round(value))}"
    if track == "rotate":
        angle = value + cell.rotate_offset * (1.0 - at)
        return f"\\frz{round(angle)}"
    if track == "clip":
        return _clip_tag(value, preset.clip_direction, cell, layout)
    raise ValueError(f"不认识的动画轨道：{track}")


def _clip_tag(frac: float, direction: str, cell, layout) -> str:
    """擦除进度 → `\\clip(x1,y1,x2,y2)`。

    盒高按真字框取（见文件头），宽度**要含字距**：字距 > 0 时漏算会让擦除全程
    左右各裁一条、擦完切 hold 又突然变宽（审计实测 1% 字距差 15px）。
    """
    width = (text_width_px(cell.text, layout.ink_height) * layout.width_scale
             + layout.letter_spacing_px * max(len(cell.text) - 1, 0))
    pad = CLIP_PAD_RATIO * layout.ink_height
    height = CLIP_HEIGHT_RATIO * layout.ink_height + 2 * pad
    left = cell.center_x - width / 2 - pad
    right = cell.center_x + width / 2 + pad
    top = layout.center_y - height / 2
    bottom = layout.center_y + height / 2
    shown = max(0.0, min(1.0, frac))
    if direction == "rtl":
        x1, x2 = right - (right - left) * shown, right
        box = (x1, top, x2, bottom)
    elif direction == "btt":
        box = (left, bottom - (bottom - top) * shown, right, bottom)
    elif direction == "ttb":
        box = (left, top, right, top + (bottom - top) * shown)
    else:  # ltr
        box = (left, top, left + (right - left) * shown, bottom)
    return "\\clip(" + ",".join(str(round(item)) for item in box) + ")"
