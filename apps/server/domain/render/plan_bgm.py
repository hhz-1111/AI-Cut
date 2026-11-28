"""时间轴里的 BGM/音效 → 施工单条目（从 plan_from_timeline 拆出来）。

只做数据搬运：帧号、增益、淡入淡出、闪避参数都是时间轴里存好的，
这里不校验也不猜；路径和输入下标由 `_PlanBuilder` 的回调给。

短素材开了循环时，这里把它展开成首尾相接的若干段：渲染层一条 BGM 只认一段，
展开后天然就是「播完一段再从素材头播下一段」，不用给 infra 的音频链加新分支。
"""

from fractions import Fraction

from ..timeline.timecode import parse_fps
from .models import BgmSpec

BGM_KINDS = ("bgm", "sfx")


def bgm_specs(timeline, index_of, details_of) -> list[BgmSpec]:
    specs: list[BgmSpec] = []
    for track in timeline.audio_tracks:
        if track.kind not in BGM_KINDS:
            continue
        details = details_of(track.asset_id)
        specs.extend(track_specs(track, index_of, timeline.fps, details))
    return specs


def track_specs(track, index_of, fps, details) -> list[BgmSpec]:
    """一条音轨 → 一条或几条施工单。素材够长（或没开循环）就原样一条。"""
    material = _material_frames(details, fps)
    if not _loops(track, material):
        return [bgm_spec(track, index_of)]
    return _loop_specs(track, index_of, material)


def bgm_spec(track, index_of) -> BgmSpec:
    return _spec_of(track, index_of(track.asset_id), track.start_frame,
                    track.end_frame, first=True, last=True)


def _loops(track, material: int) -> bool:
    """要不要展开循环。

    闪避不展开：它的触发源只有一条 `[duck_src]`，拆成多段会被同一个标签重复消费，
    ffmpeg 直接罢工。用户明确不要闪避，不为它加分支。
    """
    duck = track.ducking or {}
    return (track.loop and not duck.get("enabled") and 0 < material
            < track.end_frame - track.start_frame)


def _material_frames(details, fps) -> int:
    """素材能播多少工程帧。

    用探测帧数的**下界**：多算一帧，每个循环接头就会留一小段空白（atrim 比素材长，
    那段链提前收尾，amix 里就是静音）。少算一帧只是把接头处的素材尾巴丢掉一点，
    听感上是无缝的。

    全程用 Fraction：29.97/59.94 的探测结果是 `"30000/1001"` 这种字符串，
    `float()` 它直接抛 ValueError（2026-11-14 前 29.97 的 MP4 当 BGM 必崩）。
    """
    material_fps = _fps_of(details)
    count = int(details.frame_count or 0)
    if material_fps <= 0 or count <= 0:
        return 0
    seconds = (Fraction(count, 1) - Fraction(1, 2)) / material_fps
    return int(seconds * Fraction(fps))


def _fps_of(details) -> Fraction:
    """素材帧率：探测值，看不懂/是 0 就返回 0（调用方按"不知道"处理）。"""
    try:
        return parse_fps(details.fps)
    except (ValueError, TypeError, ZeroDivisionError):
        return Fraction(0)


def _loop_specs(track, index_of, material: int) -> list[BgmSpec]:
    """把区间切成首尾相接的几段，每段从素材头开始播。

    第一段可能从素材中间开始（段渲染的 trim_start），所以它单独算长度；
    淡入只给第一段、淡出只给最后一段，和不循环时的听感一致。
    """
    source_index = index_of(track.asset_id)
    specs: list[BgmSpec] = []
    position = track.start_frame
    first = True
    while position < track.end_frame:
        end = min(track.end_frame, position + _segment_length(track, material, first))
        specs.append(_spec_of(track, source_index, position, end,
                              first=first, last=end >= track.end_frame))
        position = end
        first = False
    return specs


def _segment_length(track, material: int, first: bool) -> int:
    """这一段能播多少帧。第一段要扣掉 trim_start，后面每段都能整条播完。"""
    if not first:
        return material
    return max(1, material - int(track.trim_start_frame or 0))


def _spec_of(track, source_index: int, start_frame: int, end_frame: int,
             first: bool, last: bool) -> BgmSpec:
    duck = track.ducking or {}
    return BgmSpec(
        id=track.id,
        source_index=source_index,
        start_frame=start_frame,
        end_frame=end_frame,
        gain_db=track.gain_db,
        fade_in_frames=track.fade_in_frames if first else 0,
        fade_out_frames=track.fade_out_frames if last else 0,
        ducking=bool(duck.get("enabled")),
        duck_threshold=float(duck.get("threshold", 0.05)),
        duck_ratio=float(duck.get("ratio", 8.0)),
        duck_attack_ms=int(duck.get("attack_ms", 20)),
        duck_release_ms=int(duck.get("release_ms", 320)),
        trim_start_frame=int(track.trim_start_frame or 0) if first else 0,
    )
