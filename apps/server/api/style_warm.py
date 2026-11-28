"""字幕样式量测（预热 + apply 共用）与后台预热调度。

为什么要"共用一份量测"：预热和 apply 会同时进入同一条源片的样式量测（用户分析完
立刻点进编辑器）。两边各量一遍是**双份满核 CPU**，实测 cold 28.4s → 并发 36.8s，
缓存还晚 6 秒才落盘。所以量测统一走 `measure_style_once`：进程内缓存 → 落盘缓存 →
同键已有 in-flight 就等它，绝不重复量。

为什么还要预热：apply-plan 冷缓存时会同步量原片字幕样式（`line_measure` 占 98.8%），
用户点进编辑器只能干等。方案落盘后先把同一份量测跑掉并落盘，apply 直接命中
（11.2s → 0.13s）。根因和实测见 docs/plans/EDITOR_INITIAL_APPLY_2026-11-19.md §5~§6。

边界：只读工程和方案；不写工程/时间轴；不触发渲染；失败只落日志（apply 自己还会量）。
延迟几秒启动 daemon 线程，别跟分析收尾、前端首屏抢 CPU；预热之间仍然串行（一条片子
一次量测就吃满一核，两条一起量会互拖）。
"""

import logging
import threading
from concurrent.futures import Future
from pathlib import Path

from ..domain.project import ProjectNotFound
from ..domain.timeline import Timeline
from ..domain.timeline.fps_convert import plan_at_fps, project_fps_of, source_fps_of
from ..domain.video.apply_plan import brolls_from_plan
from ..infra.subtitle import line_measure, measure_cache, style_measure
from . import apply_subtitles

LOGGER = logging.getLogger("cut.style_warm")

#: 分析收尾后等几秒再量：先让 job 返回、前端首屏和下一个分析任务走完。
WARM_DELAY_SEC = 2.5

#: 预热之间串行（一条片子一次量测吃满一核，两条一起量会互拖）。
_WARM_LOCK = threading.Lock()
#: 只护 _INFLIGHT 字典；量测本身不能在这把锁里跑。
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT: dict[str, Future] = {}


def measure_style_once(state, path: Path, samples: list[dict]):
    """量一次原片字幕样式：进程内缓存 → 落盘缓存 → 同键已有量测就等它。

    为什么预热和 apply 都走这里：两边同时量同一份 = 双份 CPU，而且互相拖慢；
    in-flight 让后到的那个直接等结果，不重复跑。返回 None = 源片量不出来。
    """
    key = measure_cache.cache_key(path, samples)
    cache = getattr(state, "style_probe_cache", None)
    if cache is None:
        cache = {}
        setattr(state, "style_probe_cache", cache)
    if key in cache:
        return cache[key]

    workspace = getattr(state.config, "workspace_dir", None)
    if workspace is not None:
        found, stored = measure_cache.load(workspace, key)
        if found:
            cache[key] = stored
            return stored

    with _INFLIGHT_LOCK:
        future = _INFLIGHT.get(key)
        owner = future is None
        if owner:
            future = Future()
            _INFLIGHT[key] = future
    if not owner:
        # 正在量的那份；连异常一起接过来，行为和自己量一致
        return future.result()

    try:
        result = _run_measurement(state, path, samples)
        cache[key] = result
        if workspace is not None:
            measure_cache.save(workspace, key, result)
        future.set_result(result)
        return result
    except BaseException as exc:  # noqa: BLE001 —— 异常要转给等在同一个键上的调用方
        future.set_exception(exc)
        raise
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT.pop(key, None)


def _run_measurement(state, path: Path, samples: list[dict]):
    measurer = getattr(state, "style_measurer", None) or line_measure.measure_lines
    options = getattr(state.config, "style_probe", None) or {}
    try:
        return measurer(path, samples,
                        fonts_dir=getattr(state.config, "fonts_dir", None),
                        options=options)
    except style_measure.MeasureError:
        # 源片读不出来是源片的问题；渲染阶段会报更准的人话，这里不重复喊。
        return None


def start_warm(state, project_id: str, plan: dict) -> threading.Timer | None:
    """方案落盘后调这个：延迟起 daemon 线程预热，立刻返回，绝不阻塞 job。"""
    if not project_id or not isinstance(plan, dict) or not plan.get("segments"):
        return None
    try:
        timer = threading.Timer(WARM_DELAY_SEC, _warm_once,
                                args=(state, project_id, plan))
        timer.daemon = True
        timer.name = "style-warm"
        timer.start()
    except RuntimeError:
        # 起不了线程（线程数到顶）就当没预热：不能因为省时间把分析任务搞挂
        return None
    return timer


def _warm_once(state, project_id: str, plan: dict) -> None:
    """线程里真正干活；出错不影响分析，但必须留一条日志，否则线上分不清是没预热还是坏了。"""
    try:
        timeline = _timeline_of(state, project_id)
        if timeline is None:
            return
        with _WARM_LOCK:
            apply_subtitles.warm_style(state, timeline, _brolls_of(plan, timeline))
    except Exception as exc:  # noqa: BLE001 —— 预热只省时间，apply 自己还会量
        LOGGER.warning("字幕样式预热失败（apply 会自己再量）：%s", exc, exc_info=True)


def _timeline_of(state, project_id: str):
    """读工程时间轴；工程不在了就当不用预热。"""
    try:
        record = state.repository.get(project_id)
    except ProjectNotFound:
        return None
    return Timeline.from_dict(record.timeline)


def _brolls_of(plan: dict, timeline) -> list[dict]:
    """和 apply-plan 同一套换算：方案是源帧，选样本要用工程帧的区间。"""
    at_project_fps = plan_at_fps(plan, source_fps_of(timeline),
                                 project_fps_of(timeline))
    return brolls_from_plan(at_project_fps)
