"""成片时间轴的片段表（clips）—— 原片原地剪辑的数据模型。

用户拍板走「原地剪辑」：成片帧号**永久固定**，clips 只说明每个成片帧来自源片的哪一帧。
于是字幕、空镜区间、音频片段全都只存成片帧号，一处翻译都不用写。

单位口径（只有这里和 graph 一处，别的地方别再换算一遍）：
  · timeline_start / timeline_end = 成片帧号（工程帧，int，半开区间）
  · source_in / source_out       = 源片位置，**工程帧口径**，和 base.in_frame 一模一样；
    不是源文件帧号。源片帧率和工程帧率不一样时，由 graph 用 source_fps 换算成源帧去
    trim —— 全项目只有 `fast_seek.source_trim_frames` 这一处换算。
  · 磁吸开（二期只支持开）：clips 从 0 开始、首尾相接，成片帧号连续。

老工程没有 clips：读的时候按 in_frame/out_frame 补一条，**不写回 JSON** —— 老工程
数据一个字节都不动，导出的滤镜串也逐字节不变（有测试守着）。
"""

from dataclasses import dataclass


class ClipError(ValueError):
    """clips 不合法；消息直接给剪辑师看。"""


class ClipGapError(ClipError):
    """片段之间留了空档 —— 二期只支持磁吸开。接口按 400 拒绝（参数本身能改）。"""


@dataclass(frozen=True)
class Clip:
    timeline_start: int
    timeline_end: int
    source_in: int
    source_out: int

    @property
    def frame_count(self) -> int:
        return self.timeline_end - self.timeline_start

    def covers(self, frame: int) -> bool:
        return self.timeline_start <= frame < self.timeline_end

    def source_frame_of(self, frame: int) -> int:
        """成片帧 → 源片位置（工程帧口径）。"""
        return self.source_in + (frame - self.timeline_start)

    @classmethod
    def from_dict(cls, data: dict) -> "Clip":
        return cls(
            timeline_start=int(data["timeline_start"]),
            timeline_end=int(data["timeline_end"]),
            source_in=int(data["source_in"]),
            source_out=int(data["source_out"]),
        )

    def to_dict(self) -> dict:
        return {
            "timeline_start": self.timeline_start,
            "timeline_end": self.timeline_end,
            "source_in": self.source_in,
            "source_out": self.source_out,
        }


def clips_of(base: dict, duration_frames: int) -> list[Clip]:
    """时间轴 base → 片段表。老工程没有 clips 就按 in_frame/out_frame 补一条。"""
    raw = (base or {}).get("clips")
    if raw:
        clips = [Clip.from_dict(item) for item in raw]
        check_clips(clips)
        return merge_clips(clips)
    return [_legacy_clip(base or {}, duration_frames)]


def merge_clips(clips: list[Clip]) -> list[Clip]:
    """把源片首尾相接的相邻片段并成一段。

    拆了又合、或者本来就没真正下刀的地方，片段表该收成一段 —— 收成一段就走老路径，
    滤镜串和以前逐字节一样；不收的话会白拼一次 concat，慢还没意义。
    """
    merged: list[Clip] = []
    for clip in clips:
        last = merged[-1] if merged else None
        if last is not None and last.source_out == clip.source_in:
            merged[-1] = Clip(last.timeline_start, clip.timeline_end,
                              last.source_in, clip.source_out)
            continue
        merged.append(clip)
    return merged


def _legacy_clip(base: dict, duration_frames: int) -> Clip:
    """老工程 = 一段连续源片：in_frame 起，成片长度就是那段长度。"""
    in_frame = int(base.get("in_frame", 0) or 0)
    out_frame = (int(base.get("out_frame") or 0)
                 or in_frame + max(int(duration_frames), 0))
    return Clip(0, out_frame - in_frame, in_frame, out_frame)


def has_cuts(clips: list[Clip]) -> bool:
    """有没有切点。一条片段 = 没有切点，渲染走老路径（滤镜串逐字节不变）。"""
    return len(clips) > 1


def frames_of(clips: list[Clip]) -> int:
    """成片总帧数。磁吸开后就是最后一段的终点。"""
    return clips[-1].timeline_end if clips else 0


def source_frame_of(clips: list[Clip], frame: int) -> int:
    """成片帧 → 源片位置。查不到说明片段之间有留空。"""
    for clip in clips:
        if clip.covers(frame):
            return clip.source_frame_of(frame)
    raise ClipError(f"成片第 {frame} 帧不在任何片段里：二期只支持磁吸开")


def check_clips(clips: list[Clip]) -> None:
    """结构校验：从 0 开始、首尾相接、每段都得有长度。"""
    if not clips:
        raise ClipError("片段表是空的：至少要留一段画面")
    if clips[0].timeline_start != 0:
        raise ClipGapError("二期只支持磁吸开：第一段片段必须从成片第 0 帧开始")
    for index, clip in enumerate(clips, start=1):
        _check_clip(clip, index)
        if index == 1:
            continue
        if clip.timeline_start != clips[index - 2].timeline_end:
            raise ClipGapError(
                f"二期只支持磁吸开：第 {index - 1} 段和第 {index} 段之间不能留空档")


def _check_clip(clip: Clip, index: int) -> None:
    label = f"第 {index} 段片段"
    if clip.timeline_start < 0 or clip.source_in < 0:
        raise ClipError(f"{label}的帧号是负数")
    if clip.frame_count <= 0:
        raise ClipError(f"{label}的起止反了（成片 {clip.timeline_start}~{clip.timeline_end}）")
    if clip.source_out <= clip.source_in:
        raise ClipError(f"{label}的源片起止反了（源片 {clip.source_in}~{clip.source_out}）")


def check_source_bounds(clips: list[Clip], source_total_frames: int) -> None:
    """片段不能伸到源片长度之外 —— 伸出去会渲出黑尾巴或冻住的尾帧。"""
    for index, clip in enumerate(clips, start=1):
        if clip.source_out > source_total_frames:
            raise ClipError(
                f"第 {index} 段要用到源片第 {clip.source_out} 帧（工程帧口径），"
                f"但这条源片一共只有 {source_total_frames} 帧")


def removed_ranges(old: list[Clip], new: list[Clip]) -> list[tuple[int, int]]:
    """对比新旧片段表，算出旧成片时间轴上被删掉的帧区间（半开）。

    新片段一定是旧片段里的一段（删中段 / 剪首尾，二期不做换顺序），所以先按源片区间
    找到它在旧片段里的位置，换算回旧成片帧号；两段之间的空档就是被删掉的那一截。
    """
    removed: list[tuple[int, int]] = []
    cursor = 0
    for clip in new:
        old_start = _old_position(old, clip)
        if old_start > cursor:
            removed.append((cursor, old_start))
        cursor = old_start + clip.frame_count
    tail = frames_of(old)
    if cursor < tail:
        removed.append((cursor, tail))
    return removed


def _old_position(old: list[Clip], clip: Clip) -> int:
    """这段新片段在旧成片时间轴上的起点。

    按源片起点定位：正常剪辑它整段落在某一段旧片段里（删中段/剪首尾），
    「合并下一段」时它会横跨两段源片相接的旧片段 —— 起点仍落在第一段里。
    """
    for old_clip in old:
        if old_clip.source_in <= clip.source_in < old_clip.source_out:
            return old_clip.timeline_start + (clip.source_in - old_clip.source_in)
    raise ClipError(
        f"源片第 {clip.source_in} 帧不在原来的片段表里，剪辑结果对不上源片")


def clamp_ranges_to_duration(items: list[dict], duration_frames: int) -> list[dict]:
    """剪辑把成片变短了：只存帧号的那些区间（空镜/BGM）要收回尾巴。

    不收的话渲染期才发现「空镜超出了视频长度」，用户已经等了半天。
    字幕有自己的一套（原地不动 / 一起前移），不走这里。
    """
    kept = []
    for raw in items:
        begin = int(raw["start_frame"])
        if begin >= duration_frames:
            continue
        kept.append({**raw, "end_frame": min(int(raw["end_frame"]), duration_frames)})
    return kept


def crop_clips(clips: list[Clip], start_frame: int, end_frame: int) -> list[Clip]:
    """把片段表裁成 [start_frame, end_frame) 并重基到 0（分段预渲用）。"""
    cropped = []
    for clip in clips:
        begin = max(clip.timeline_start, start_frame)
        finish = min(clip.timeline_end, end_frame)
        if finish <= begin:
            continue
        cropped.append(Clip(begin - start_frame, finish - start_frame,
                            clip.source_frame_of(begin),
                            clip.source_frame_of(finish - 1) + 1))
    return cropped
