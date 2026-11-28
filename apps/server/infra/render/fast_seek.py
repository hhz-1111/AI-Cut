"""输入侧 `-ss` 快速定位：把"段起点"算成 seek 秒数 + 保留帧数（纯计算）。

为什么单独一个文件：这个决定同时影响视频 trim、音频 atrim、ffmpeg 命令行三处，
必须用**同一份**数字，否则音画各说各的。这里不碰 ffmpeg，只出数字，方便单独测。

默认开（`CUT_FAST_SEEK=0/false/off` 关）。关的时候 `plan_for()` 返回 None，
graph/runner 走的还是老路，滤镜串和命令行逐字节不变（有快照测试守着）。

两个关键口径（实测依据见 docs/HANDOFF_2026-11.md 的 `-ss` 快速定位一节）：
  · `-ss` 用**源 fps**换算（`start_frame/工程fps` 是秒，`source_fps` 只用来把工程帧
    换成源帧再算秒，和 graph 原来的 trim 换算同源）；
  · 秒数**向下取到微秒**：保证第一个保留帧的 pts 落在 `-ss` 之后（不会向上取整丢一帧），
    又离它不到 1 微秒（不会把前一帧带进来）。
"""

import math
import os
from dataclasses import dataclass

from ...domain.render.models import RenderPlan
from ...domain.timeline.timecode import frame_to_sec

#: 灰度开关名。只有这里读它，避免同一开关两处解析漂移。
FLAG_ENV = "CUT_FAST_SEEK"

#: 显式关：不设 = 默认开；设成这些值才关。
_FALSY = {"0", "false", "off", "no"}

#: 给 build_graph 用的哨兵：按开关自动判断（测试里可以显式传 None / SeekPlan）。
AUTO = object()


@dataclass(frozen=True)
class SeekPlan:
    """一次快进定位的结论，单位都写在字段名里。"""

    #: 源文件里第一个要保留的源帧号（= 老路径 trim 的 start_frame）
    start_src_frame: int
    #: 从 seek 点往后保留多少源帧（= 老路径 end_frame - start_frame）
    count_src_frames: int
    #: ffmpeg 输入侧 `-ss` 的秒数（向下取到微秒）
    offset_sec: float
    #: 只对这一个输入加 `-ss`（base 的下标）；空镜/BGM/贴图输入一律不加
    base_input: int
    #: 输入已经跳了 offset_sec，音频为了保持和旧路径同样的相对关系还要补裁多少秒
    audio_skip_sec: float


def enabled(env=None) -> bool:
    """开关。默认开：不设 = 开；设成 0/false/off/no 才关（灰度转正 2026-11-13）。"""
    raw = (env or os.environ).get(FLAG_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in _FALSY


def plan_for(plan: RenderPlan, env=None) -> SeekPlan | None:
    """算出这次的 seek 参数；不满足条件就返回 None（调用方走老路径）。

    不启用的情况：
      · 开关关；段起点就是 0（没有可跳的）；
      · 换算出来第一帧不是源帧号 >0 的（避免把 0 帧 seek 成负数之类）；
      · **有剪辑切点**：一次 `-ss` 只能跳一个点，多段 trim+concat 跳不了，退回旧路。
    """
    if not enabled(env):
        return None
    base = plan.base
    if base.clips:
        return None
    source_fps = base.source_fps or float(plan.fps)
    if base.start_frame <= 0 or source_fps <= 0:
        return None
    start_src, end_src = base_trim_frames(plan)
    if start_src <= 0 or end_src <= start_src:
        return None
    offset_sec = _floor_micros(start_src / source_fps)
    if offset_sec <= 0:
        return None
    # 老路径里音频从 base.start_frame/工程fps 开始；seek 到的是视频起点。
    # 同帧率工程两者相等（残差 0）；fps 解耦工程把旧有的亚帧差原样保留。
    audio_start_sec = float(frame_to_sec(base.start_frame, plan.fps))
    audio_skip = max(0.0, audio_start_sec - offset_sec)
    if audio_skip < 1e-6:
        audio_skip = 0.0      # 微秒级残差是浮点噪声，不值得为它多插一句 atrim
    return SeekPlan(
        start_src_frame=start_src,
        count_src_frames=end_src - start_src,
        offset_sec=offset_sec,
        base_input=base.source_index,
        audio_skip_sec=audio_skip,
    )


def base_trim_frames(plan: RenderPlan) -> tuple[int, int]:
    """工程帧的起点/终点 → 源帧；同帧率直接返回（旧工程零差异）。

    2026-11-13 起工程 fps 和源片 fps 解耦：trim 帧号要先换回源帧。
    这个函数原来在 graph.py，挪到这里是为了让"seek/trim/atrim"三处共用一份换算。
    """
    base = plan.base
    return source_trim_frames(plan, base.start_frame,
                              base.start_frame + base.frame_count)


def source_trim_frames(plan: RenderPlan, start_frame: int,
                       end_frame: int) -> tuple[int, int]:
    """任意一段工程帧 → 源帧。剪辑片段表（clips）的 trim 也走这一处。

    全项目只有这里做 fps 解耦换算：工程帧率 == 源片帧率时原样返回，
    所以老工程（相等）和剪辑片段表在新工程（相等）里都不产生额外滤镜。
    """
    source_fps = plan.base.source_fps or float(plan.fps)
    if abs(source_fps - float(plan.fps)) <= 1e-6:
        return start_frame, end_frame
    ratio = source_fps / float(plan.fps)
    return int(round(start_frame * ratio)), int(round(end_frame * ratio))


def _floor_micros(value: float) -> float:
    """向下取到微秒。向上取整会让目标帧的 pts 小于 -ss，第一帧被丢掉。"""
    return math.floor(value * 1_000_000) / 1_000_000
