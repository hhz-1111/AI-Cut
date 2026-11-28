"""「识别当前空镜段字幕」只读接口：把一段成片帧区间对应的原片字幕取出来。

为什么只读：前端拿到行之后并进字幕草稿（一次撤销、自动保存），后端不写时间轴，
也就不需要乐观锁 —— 版本号对不上也不会覆盖任何东西。

P0 限制：工程有剪辑切点（`base.clips` 多段）时直接 422。有切点后"成片帧"和
"源片位置"不是同一个数，按段换算会整体错位；先不做，等人话提示。
（方案见 docs/plans/SUBTITLE_SYSTEM_OPTIMIZATION_2026-11-28.md §4 P0）
"""

from pydantic import BaseModel, Field

from ..domain.timeline import Timeline
from ..domain.timeline.clips import ClipError, clips_of, has_cuts
from ..domain.timeline.fps_convert import project_fps_of, script_at_fps, source_fps_of
from ..domain.video.subtitle_detect import lines_in_range
from . import apply_support


class DetectSubtitlesRequest(BaseModel):
    """成片帧半开区间 `[start_frame, end_frame)`。"""

    start_frame: int
    end_frame: int


class DetectSubtitlesLine(BaseModel):
    """一条上屏字幕（不含 id / 样式，前端自己发 id、继承工程样式）。"""

    start_frame: int
    end_frame: int
    text: str


class DetectSubtitlesResponse(BaseModel):
    """lines 为空也是成功：`reason` 说明为什么空（no_script / no_lines）。"""

    lines: list[DetectSubtitlesLine] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    reason: str = ""


class SubtitleDetectError(ValueError):
    """区间或工程状态不满足，消息直接给人看（路由翻 422）。"""


def detect_subtitles(state, project_id: str, start_frame: int,
                     end_frame: int) -> dict:
    """按区间取原片字幕；只读，不落盘、不上锁、不量样式、不调模型。"""
    record = apply_support.project_record(state, project_id)
    timeline = Timeline.from_dict(record.timeline)
    start, end, end_warning = _checked_range(timeline, start_frame, end_frame)
    _reject_cuts(timeline)
    warnings = [end_warning] if end_warning else []
    asset_id = str(timeline.base.get("asset_id", ""))
    if not asset_id:
        warnings.append("这个工程还没指定源片，识别不了原片字幕")
        return {"lines": [], "warnings": warnings, "reason": "no_script"}
    script = apply_support.script_of_source(state, asset_id)
    if script is None:
        warnings.append("这条片子还没读到原片字幕，先重新分析一次再识别")
        return {"lines": [], "warnings": warnings, "reason": "no_script"}

    project_fps = project_fps_of(timeline)
    project_script = script_at_fps(script, source_fps_of(timeline), project_fps)
    lines = lines_in_range(project_script, start, end, float(project_fps))
    if not lines:
        warnings.append("这个区间在原片文案里没有字幕")
        return {"lines": [], "warnings": warnings, "reason": "no_lines"}
    return {"lines": lines, "warnings": warnings, "reason": ""}


def _checked_range(timeline, start_frame: int, end_frame: int):
    """校验区间；超出片尾就截断并给提醒（不报错）。返回 (start, end, warning)。"""
    duration = int(timeline.duration_frames or 0)
    start, end = int(start_frame), int(end_frame)
    if start < 0:
        raise SubtitleDetectError("区间起点不能是负数")
    if end <= start:
        raise SubtitleDetectError(
            f"区间起止反了（{start} → {end}），结束帧要比开始帧大")
    if duration > 0 and start >= duration:
        raise SubtitleDetectError(
            f"区间不在成片里：成片一共 {duration} 帧，起点是第 {start} 帧")
    if duration > 0 and end > duration:
        return start, duration, f"区间超出片长，已按片尾 {duration} 帧截断"
    return start, end, ""


def _reject_cuts(timeline) -> None:
    """有剪辑切点先不做：成片帧 ≠ 源片位置，按段换算会错位。"""
    try:
        clips = clips_of(timeline.base, int(timeline.duration_frames or 0))
    except ClipError as exc:
        raise SubtitleDetectError(f"这条片子的剪辑片段表有问题：{exc}") from exc
    if has_cuts(clips):
        raise SubtitleDetectError("这条片子有剪辑切点，暂不支持按段识别")
