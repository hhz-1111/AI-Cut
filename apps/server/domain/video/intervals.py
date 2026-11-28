"""把编辑器里的空镜区间列表变成时间轴 brolls。

跟 `apply_plan.py` 的分工：
  · apply_plan：从 AI 分镜计划的固定段映射（自动出片用）
  · 这里：直接收人工编辑后的**任意区间**（拖边界/新增/拆分/合并/删除后写回）

规则跟时间轴一致：半开区间 `[start_frame, end_frame)`、按起点排好、互不重叠、
不超出视频时长、每段不短于 `ValidationConfig.min_broll_frames`。
只做纯数据转换/校验；素材在不在、能不能用由接口拿着素材库去查。
"""

from ..timeline.validator import ValidationConfig

# 空镜最短帧数。跟时间轴校验器用同一条线：比它短的话成片会被校验拦下来。
MIN_INTERVAL_FRAMES = ValidationConfig().min_broll_frames


class IntervalError(ValueError):
    """手工空镜区间不合法。消息直接给人看。"""


def brolls_from_intervals(intervals: list[dict], project: str,
                          duration_frames: int) -> list[dict]:
    """区间列表 → 时间轴 brolls（按请求顺序编号，请求已经保证有序）。

    空列表是合法的：表示把所有空镜都恢复成原片画面。
    """
    rows: list[dict] = []
    previous: tuple[int, int] | None = None

    for index, interval in enumerate(intervals):
        start, end = _checked_span(interval, index, duration_frames, previous)
        rows.append(_broll(index + 1, start, end, interval, project))
        previous = (start, end)
    return rows


def _checked_span(interval: dict, index: int, duration_frames: int,
                  previous: tuple[int, int] | None) -> tuple[int, int]:
    """校验一个区间，返回它的帧号范围。"""
    start, end = int(interval.get("start_frame", 0)), int(interval.get("end_frame", 0))
    label = f"第 {index + 1} 个空镜区间"

    if start >= end:
        raise IntervalError(f"{label}的起止不对：{start} → {end}（结束必须大于开始）")
    if start < 0 or end > duration_frames:
        raise IntervalError(f"{label}超出了视频时长（总长 {duration_frames} 帧）")
    if end - start < MIN_INTERVAL_FRAMES:
        raise IntervalError(
            f"{label}只有 {end - start} 帧，太短了会一闪而过，"
            f"至少要 {MIN_INTERVAL_FRAMES} 帧")
    _check_order(label, start, previous)
    if not str(interval.get("asset_id", "")):
        raise IntervalError(f"{label}还没选素材")
    return start, end


def _check_order(label: str, start: int,
                 previous: tuple[int, int] | None) -> None:
    """区间必须按起点排好、且不能压在一起。"""
    if previous is None:
        return
    previous_start, previous_end = previous
    if start < previous_start:
        raise IntervalError(f"空镜区间要按起点排序：{label}的起点比上一个还早")
    if start < previous_end:
        raise IntervalError(
            f"{label}和上一个空镜区间压在一起了，重叠 {previous_end - start} 帧")


def _broll(number: int, start: int, end: int, interval: dict, project: str) -> dict:
    """一条手工空镜区间 → 时间轴 broll。id 编号从 1 开始。

    `src_in_frame` 是素材原生帧（渲染层 `trim=start_frame` 同口径）；
    没传 = 0，保持旧行为（从素材开头）。越界/剩余不足由接口层拿素材时长校验。
    """
    category = str(interval.get("category", ""))
    return {
        "id": f"br_manual_{number}",
        "start_frame": start,
        "end_frame": end,
        "status": "manual",
        "confidence": 1.0,
        "asset": {"asset_id": str(interval["asset_id"]),
                  "src_in_frame": int(interval.get("src_in_frame", 0) or 0)},
        "fit": {"mode": "cover_crop"},
        "locked": False,
        "semantics": {
            "project": project,
            "category": category,
            "category_short": str(interval.get("category_short", "")),
            "origin": str(interval.get("origin") or "manual"),
        },
    }
