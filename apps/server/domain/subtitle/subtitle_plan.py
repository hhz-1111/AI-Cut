"""原片剪辑之后，把现有字幕行按成片帧号重排（截断 / 删除 / 前移）。

为什么不复用 `api/apply_subtitles.py`：那套是"空镜把原片盖住了，要给被盖的段重新
生成新字幕"，得读源片文案、重新断句；剪辑只是把**已经有的行**挪一挪、裁一裁，
一个字都不用重新生成。两件事撞在一个函数里，改一个必然碰坏另一个。

两条口径（用户拍板，见 EDITOR_PHASE_1_2_3_HANDOFF §4.3）：
  · 字幕默认**不跟片段一起删**：行留在原成片帧号上，只有超出新成片时长的才截断/删掉；
  · 「一起前移」：删除区之后的行按累计删除长度前移，跨删除区的行截断在删除区起点，
    整行落在删除区里的删掉。
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ReflowResult:
    """重排结果。not_moved 是"留在原地没动的行数"，前端拿它弹一起前移的提示。"""

    lines: list[dict] = field(default_factory=list)
    dropped: int = 0
    moved: int = 0
    not_moved: int = 0


def reflow_lines(lines: list[dict], removed_ranges: list[tuple[int, int]],
                 *, new_duration: int, shift: bool = False) -> ReflowResult:
    """按切点重排字幕行。removed_ranges 是**旧成片帧号**上被删掉的区间（半开）。

    shift=False 时字幕原地不动，只把超出新时长的尾巴裁掉 —— 不裁的话时间轴校验会报
    「字幕超出了视频时长」，导出前就被拦住。
    """
    mapped = [(line, _shift_line(line, removed_ranges) if shift
               else _clamp_line(line, new_duration)) for line in lines]
    kept = [(before, after) for before, after in mapped if after is not None]
    result = {"lines": [after for _, after in kept],
              "dropped": len(mapped) - len(kept)}
    if shift:
        return ReflowResult(**result, moved=sum(1 for before, after in kept
                                                if after is not before))
    return ReflowResult(**result, not_moved=sum(1 for before, after in kept
                                                if _starts_after(before, removed_ranges)))


def _clamp_line(line: dict, new_duration: int) -> dict | None:
    """这一行留在原帧号，只裁掉超出新成片时长的部分。"""
    start = int(line["start_frame"])
    end = int(line["end_frame"])
    if start >= new_duration:
        return None
    if end > new_duration:
        return {**line, "end_frame": new_duration}
    return line


def _shift_line(line: dict, removed_ranges: list[tuple[int, int]]) -> dict | None:
    """这一行跟着视频前移；整个落在删除区里的行返回 None（没有时间可以显示）。"""
    start = _shift_frame(int(line["start_frame"]), removed_ranges)
    end = _shift_frame(int(line["end_frame"]), removed_ranges)
    if end <= start:
        return None
    if start == int(line["start_frame"]) and end == int(line["end_frame"]):
        return line
    return {**line, "start_frame": start, "end_frame": end}


def _shift_frame(frame: int, removed_ranges: list[tuple[int, int]]) -> int:
    """旧成片帧 → 新成片帧。落在删除区里就夹到删除区在新区间上的起点。"""
    removed = 0
    for start, end in removed_ranges:
        if frame >= end:
            removed += end - start
            continue
        if frame > start:
            return start - removed
        break
    return frame - removed


def _starts_after(line: dict, removed_ranges: list[tuple[int, int]]) -> bool:
    return bool(removed_ranges) and int(line["start_frame"]) >= removed_ranges[0][0]
