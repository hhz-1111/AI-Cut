"""OCR 密集补扫：按固定步长抽帧重读，只修/补旧文案的错字和时间缺口。

为什么单独一个文件：`script_reader.py` 已经 327 行，再放采样/合并/修复逻辑会
超过 400 行硬上限（AGENTS §2.2）。OCR 调用本身仍然复用 script_reader 的
`BatchReader` / `PROMPT` / `_answers_of`，这里只多一层"怎么采样、怎么合并"。

**什么时候用**（显式触发，默认不参与任何分析）：
  · 用户反馈"画面明明有字，字幕/文案却读错或没读到"；
  · 对某条片子跑一次补扫，只扫空镜覆盖的帧范围，不是整条无脑扫。
**为什么按步长密集抽**：现有主流程只按"像素检测出的字幕区间"每段抽 3 帧；
检测点被动画/切镜带偏时，3 帧可能都落在别的字幕上（d42：10.2s 读成 9.8s 的
「没有基础啊」，19.1s 读成 16.7s 的「每天20分钟」）。密集采样能绕开检测点误差。
"""

import os
from dataclasses import dataclass, field

from ...domain.video.script import Caption, VideoScript
from ..media import probe
from .script_reader import (FRAMES_PER_SPOT, BatchReader, _answers_of,
                            mimo_batch_reader)
from .vision import VisionUnavailable, extract_frames, ocr_width

#: 密集补扫采样步长（帧）。12 帧 @25fps ≈ 0.48s；外置到环境变量方便按片子调。
DENSE_STEP_FRAMES = int(os.environ.get("MIMO_DENSE_STEP_FRAMES") or 12)
#: 一次补扫最多发几个请求（每请求 3 帧）—— 上限防止对长片无脑烧钱。
DENSE_MAX_REQUESTS = int(os.environ.get("MIMO_DENSE_MAX_REQUESTS") or 40)


@dataclass(frozen=True)
class DenseReading:
    """一次密集补扫的结果。frames 是实际采样帧，truncated = 被请求上限截断。"""

    captions: list[Caption] = field(default_factory=list)
    frames: list[int] = field(default_factory=list)
    requests: int = 0
    truncated: bool = False


@dataclass(frozen=True)
class DenseMerge:
    """补扫结果并回旧文案后的账：修了哪些、补了哪些。"""

    captions: list[Caption] = field(default_factory=list)
    repaired: list[Caption] = field(default_factory=list)
    added: list[Caption] = field(default_factory=list)


def merge_ranges(ranges) -> list[tuple[int, int]]:
    """把 [start, end) 范围按重叠/相接合并，返回升序。"""
    merged: list[list[int]] = []
    for start, end in sorted((int(a), int(b)) for a, b in ranges if int(b) > int(a)):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def dense_sample_frames(ranges, step_frames: int = DENSE_STEP_FRAMES) -> list[int]:
    """按固定步长采样；每个范围补一根尾帧，避免最后一段字正好在两采样点之间。"""
    step = max(1, int(step_frames))
    frames: list[int] = []
    for start, end in merge_ranges(ranges):
        run = list(range(start, end, step))
        if run and run[-1] != end - 1:
            run.append(end - 1)
        frames.extend(run)
    return sorted(set(frames))


def read_captions_dense(video, ranges, *, step_frames: int = DENSE_STEP_FRAMES,
                        max_requests: int = DENSE_MAX_REQUESTS,
                        reader: BatchReader | None = None,
                        key: str = "") -> DenseReading:
    """在给定帧范围内密集抽帧，读回带帧号的字幕条。

    复用主流程的 BatchReader（一次 3 帧）和同一套 PROMPT；只多做"隔固定步长取样"。
    请求数超过 max_requests 时截断（先保前半段），并标记 truncated。
    """
    info = probe(video)
    frames = dense_sample_frames(ranges, step_frames)
    limit_frames = max(1, int(max_requests)) * FRAMES_PER_SPOT
    truncated = len(frames) > limit_frames
    frames = frames[:limit_frames]
    if not frames:
        return DenseReading()

    groups = [frames[index:index + FRAMES_PER_SPOT]
              for index in range(0, len(frames), FRAMES_PER_SPOT)]
    read = reader or mimo_batch_reader(key)
    panels = _panels_of(video, frames, info.fps, groups)
    texts: dict[int, str] = {}
    # 串行问：补扫是显式维护动作，量小（默认最多 40 请求）；实测并发 4 路打 qwen
    # 会限流空回，整轮白花钱。全空再补问一次（空回可能是限流，不是真没字幕）。
    for group, panel in zip(groups, panels):
        group_texts = _ask_group(read, group, panel, info.fps)
        if not any(group_texts):
            group_texts = _ask_group(read, group, panel, info.fps)
        for frame, text in zip(group, group_texts):
            texts[frame] = text
    captions = _captions_from_samples(frames, texts, ranges, step_frames)
    return DenseReading(captions=captions, frames=frames, requests=len(groups),
                        truncated=truncated)


def merge_dense_captions(existing, dense: list[Caption]) -> DenseMerge:
    """把密集结果并回旧文案：单句原位改字，多条盖住旧句才拆开，缺的才新增。

    为什么"能拆就拆"：旧 OCR 有时把相邻两句真字幕并成一条、文字只取了其中一句
    （d42：245-297 实际是「年纪大」+「没有基础啊」两句）。这时只改文字会丢掉另一句，
    按密集结果的边界把旧条拆开才对。
    """
    rows = sorted((Caption(int(item.start_frame), int(item.end_frame),
                           str(item.text or "")) for item in existing),
                  key=lambda item: item.start_frame)
    dense_rows = sorted((cap for cap in dense if str(cap.text or "").strip()),
                        key=lambda item: item.start_frame)
    repaired: list[Caption] = []
    added: list[Caption] = []
    used: set[int] = set()
    result: list[Caption] = []

    for old in rows:
        picked = [index for index, cap in enumerate(dense_rows) if _overlap(cap, old) > 0]
        if not picked or not str(old.text or "").strip():
            result.append(old)
            continue
        used.update(picked)
        pieces, fixes = _merge_old_row(old, [dense_rows[index] for index in picked])
        result.extend(pieces)
        repaired.extend(fixes)

    for index, cap in enumerate(dense_rows):
        if index in used or any(_overlap(cap, old) > 0 for old in rows):
            continue
        added_cap = Caption(cap.start_frame, cap.end_frame, str(cap.text).strip())
        result.append(added_cap)
        added.append(added_cap)

    result.sort(key=lambda item: item.start_frame)
    return DenseMerge(captions=_merge_same_runs(result), repaired=repaired,
                      added=added)


def _merge_old_row(old: Caption, candidates: list[Caption]
                   ) -> tuple[list[Caption], list[Caption]]:
    """一条旧文案怎么并：同文不动；单条就原位改字；多条且覆盖过半就按边界拆。"""
    if len(candidates) == 1:
        text = str(candidates[0].text).strip()
        if text == str(old.text).strip():
            return [old], []
        fixed = Caption(old.start_frame, old.end_frame, text)
        return [fixed], [fixed]
    pieces = _split_by_dense(candidates, old)
    covered = sum(_overlap(cap, old) for cap in candidates)
    if pieces and covered * 2 >= (old.end_frame - old.start_frame):
        return pieces, pieces
    best = max(candidates, key=lambda cap: _overlap(cap, old))
    fixed = Caption(old.start_frame, old.end_frame, str(best.text).strip())
    return [fixed], [fixed]


def _split_by_dense(candidates: list[Caption], old: Caption) -> list[Caption]:
    """把旧条按密集结果的换字点拆开；首尾分别贴住旧条的首尾（不让旧覆盖露空）。"""
    boundaries = [old.start_frame]
    for cap in candidates[1:]:
        start = max(cap.start_frame, old.start_frame + 1)
        if start > boundaries[-1]:
            boundaries.append(min(start, old.end_frame))
    boundaries.append(old.end_frame)
    pieces: list[Caption] = []
    for index, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        if end <= start:
            continue
        text = str(candidates[min(index, len(candidates) - 1)].text).strip()
        pieces.append(Caption(start, end, text))
    return pieces


def _overlap(first: Caption, second: Caption) -> int:
    return min(first.end_frame, second.end_frame) - max(first.start_frame, second.start_frame)


def suspect_ranges(existing, ranges, *, min_gap: int = DENSE_STEP_FRAMES
                   ) -> list[tuple[int, int]]:
    """便宜的"哪里可能漏"钩子：返回范围内没有旧文案盖住的缺口。

    第一版只做这一种判断（画面有字但检测区间整段没读到）；错字/时间错位靠
    显式补扫整段空镜范围。留着这个函数是为了以后先扫缺口再决定是否全段补。
    """
    covered = [(int(item.start_frame), int(item.end_frame))
               for item in existing if str(item.text or "").strip()]
    suspects: list[tuple[int, int]] = []
    for start, end in merge_ranges(ranges):
        cursor = start
        for covered_start, covered_end in sorted(covered):
            if covered_end <= cursor:
                continue
            if covered_start >= end:
                break
            if covered_start > cursor:
                suspects.append((cursor, min(covered_start, end)))
            cursor = max(cursor, covered_end)
            if cursor >= end:
                break
        if cursor < end:
            suspects.append((cursor, end))
    return [(a, b) for a, b in suspects if b - a >= min_gap]


def script_with_dense(script: VideoScript, dense: DenseMerge) -> VideoScript:
    """用补扫结果替换整份文案（asset_id 不变）。"""
    return VideoScript(asset_id=script.asset_id, captions=tuple(dense.captions))


def _panels_of(video, frames, fps, groups) -> list[list[bytes]]:
    """一次抽完所有帧再按请求切开 —— 别每个请求开一次 ffmpeg。"""
    picked = [frame for group in groups for frame in group]
    extracted = extract_frames(video, picked, width=ocr_width(), fps=fps)
    panels: list[list[bytes]] = []
    cursor = 0
    for group in groups:
        panels.append(extracted[cursor:cursor + len(group)])
        cursor += len(group)
    return panels


def _ask_group(read: BatchReader, group: list[int], panel: list[bytes],
               fps) -> list[str]:
    """问一组 3 帧；失败当这组没读到（补扫不拖垮整条片子）。"""
    times = [frame / float(fps) for frame in group]
    try:
        answers = read(panel, times)
    except VisionUnavailable:
        answers = []
    return _answers_of(answers, len(group))


def _captions_from_samples(frames: list[int], texts: dict[int, str],
                           ranges, step_frames: int) -> list[Caption]:
    """采样帧 → 字幕条：相邻同文合并，起止用实际采样帧号。"""
    merged_ranges = merge_ranges(ranges)
    captions: list[Caption] = []
    run_start: int | None = None
    run_text = ""

    for index, frame in enumerate(frames):
        text = str(texts.get(frame, "") or "").strip()
        if run_start is not None and text != run_text:
            # 换字了：这一条止于新字的第一个采样点；跨范围时止于上个范围末尾。
            if _range_of(run_start, merged_ranges) == _range_of(frame, merged_ranges):
                end = frame
            else:
                end = _end_for(frames[max(index - 1, 0)], merged_ranges)
            if run_text:
                captions.append(Caption(run_start, end, run_text))
            run_start, run_text = (frame, text) if text else (None, "")
        elif run_start is None and text:
            run_start, run_text = frame, text

    if run_start is not None and run_text:
        captions.append(Caption(run_start, _end_for(frames[-1], merged_ranges), run_text))
    return _merge_same_runs(captions, step_frames)


def _range_of(frame: int, merged_ranges) -> tuple[int, int] | None:
    for start, end in merged_ranges:
        if start <= frame < end:
            return (start, end)
    return None


def _end_for(frame: int, merged_ranges) -> int:
    """一条字幕的结束帧：落在哪个范围内就最多到那个范围的止。"""
    found = _range_of(frame, merged_ranges)
    return found[1] if found is not None else frame + 1


def _merge_same_runs(captions: list[Caption],
                     step_frames: int = DENSE_STEP_FRAMES) -> list[Caption]:
    """相邻同文合并（空档不超过一个采样步长就算同一句，采样点之间必然有间隙）。"""
    merged: list[Caption] = []
    for row in captions:
        if (merged and row.text == merged[-1].text
                and row.start_frame - merged[-1].end_frame <= step_frames):
            merged[-1] = Caption(merged[-1].start_frame, row.end_frame, row.text)
            continue
        merged.append(row)
    return merged
