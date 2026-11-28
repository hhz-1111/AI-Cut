"""数字人成片整轨字幕：去标点、按 16 格安全宽度断行、按字宽估时间。

为什么要在这里重新生成字幕：数字人原片是飞影直出的，画面里烧的字幕带标点、
一句就是一长行；「应用到工程」要把它们换成本工具竖屏字幕的口径。
这里没有可用的词级时间戳（那版 MiMo ASR 只回文字、已下线），所以时间只能按
去标点后的显示宽度估算。

纯函数：不读时间轴、不碰素材和文件。断行与分帧复用
`domain/video/subtitle_reflow.py` —— 跟智能换空镜、编辑器手动断句重排是同一套
上屏宽度口径，别在这里再写一份。
"""

import re

from ..subtitle.provenance import ORIGIN_DIGITAL_HUMAN

from ..subtitle.style_spec import SubtitleStyleSpec
from ..video.subtitle_reflow import (
    MAX_CUE_CELLS,
    _allocate_frames,
    display_width,
    reflow_lines,
    split_text_to_cues,
)

#: 上屏前要丢掉的字符（契约 §3.2）：中英文标点、引号、括号、各种空白。
DROP_CHARS = "，。！？；：、,.!?;:…—～~“”‘’\"'（）()【】《》<> \t\r\n"

#: 语块断点 = 标点串之后。负向断言让连写的标点（"……"、"！？"）留在同一块里，
#: 这样 raw 不会从半个标点开始。
_CLAUSE_BREAK = re.compile(
    r"(?<=[。！？；：，、,.!?;:…—～~\n])(?![。！？；：，、,.!?;:…—～~\n])")

# 跟 subtitle_reflow 一样留一丁点容差：42 个英文格按浮点累加会差一点点
_WIDTH_EPS = 1e-9

#: 对齐时每条字幕边界至少留这么久，避免两条字幕压成 0 帧/0.01 秒。
MIN_ALIGNED_SEC = 0.12
#: VAD 语音段之间小于这个时长的停顿不算"可断句的停顿"。
MIN_GAP_SEC = 0.12
#: 边界离停顿超过这么多秒就不吸；宁可按字宽插值，也不硬拉到一个远处的停顿。
SNAP_WINDOW_SEC = 1.5


def strip_punctuation(text: str) -> str:
    """去掉标点、引号、括号和空白，只留真正要上屏的字。"""
    return "".join(char for char in str(text or "") if char not in DROP_CHARS)


def timed_clauses(text: str, duration_sec: float,
                  speech_spans: list[tuple[float, float]] | None = None) -> list[dict]:
    """按标点切语块；有真实语音段时把边界对齐到停顿，否则按显示宽度均摊。

    speech_spans 是 VAD 量出来的真实语音段 [(start_sec, end_sec)]（半开区间）。
    它解决的是"字宽均摊 vs 真实语速/气口"的漂移：字幕和空镜的切点都跟着真实停顿走。
    """
    clauses = _clauses_of(text)
    total = float(duration_sec or 0)
    if not clauses or total <= 0:
        return []
    weights = [display_width(clean) for _raw, clean in clauses]
    bounds = _boundaries(weights, total)
    spans = _clean_spans(speech_spans, total)
    if spans:
        bounds = _aligned_bounds(bounds, weights, spans, total)
    return [{"index": index, "raw": raw, "text": clean,
             "start_sec": bounds[index], "end_sec": bounds[index + 1],
             "duration_sec": bounds[index + 1] - bounds[index]}
            for index, (raw, clean) in enumerate(clauses)]


def subtitles_of(text: str, duration_frames: int, fps,
                 speech_spans: list[tuple[float, float]] | None = None) -> list[dict]:
    """整轨字幕行：去标点、每行 ≤16 格、时间首尾相接；总帧数严格不变。"""
    clauses = timed_clauses(text, _frames_to_sec(duration_frames, fps),
                            speech_spans=speech_spans)
    total = int(duration_frames or 0)
    if not clauses or total <= 0:
        return []
    lines = _lines_of_clauses(clauses, total, fps)
    reflowed, _changed = reflow_lines(lines, fps)
    if not _within_width(reflowed):
        # reflow 在帧数不够拆时会整行原样留下（它不许挤出 0 帧碎片），
        # 但这里的硬约束是"每行不超宽"，所以退回自己按 16 格切。
        reflowed = _lines_from(_cues_of(text), total)
    return [{**line, "id": f"sub_{index:03d}", "origin": ORIGIN_DIGITAL_HUMAN}
            for index, line in enumerate(reflowed)]


def default_style() -> dict:
    """数字人竖屏默认字幕样式（复用工程级字幕样式的默认值）。"""
    return SubtitleStyleSpec().to_dict()


def _clauses_of(text: str) -> list[tuple[str, str]]:
    """按标点切语块，返回 [(带标点原文, 去标点文本)]；去完是空的块丢掉。"""
    clauses = []
    for piece in _CLAUSE_BREAK.split(str(text or "")):
        raw = piece.strip()
        clean = strip_punctuation(raw)
        if clean:
            clauses.append((raw, clean))
    return clauses


def _boundaries(weights: list[float], total: float) -> list[float]:
    """按宽度比例的累计时间边界，最后一块正好收在 total。"""
    width = sum(weights)
    done, bounds = 0.0, [0.0]
    for index, weight in enumerate(weights):
        done += weight
        bounds.append(total if index == len(weights) - 1 else total * done / width)
    return bounds


def _aligned_bounds(bounds: list[float], weights: list[float],
                    spans: list[tuple[float, float]], total: float) -> list[float]:
    """把每个内部边界按顺序吸到最近的 VAD 停顿；没停顿的边界按字宽插值。"""
    gaps = _gap_centers(spans)
    if not gaps or total < len(weights) * MIN_ALIGNED_SEC:
        return bounds
    values = _assign_gaps(bounds[1:-1], gaps)
    _fill_missing(values, weights, total)
    return _monotonic(values, total)


def _clean_spans(spans: list[tuple[float, float]] | None,
                 total: float) -> list[tuple[float, float]]:
    """VAD 语音段清洗：夹进片长、按起点排序、挨得太近的合并。"""
    rows = []
    for start, end in spans or []:
        left = max(0.0, min(float(start), total))
        right = max(left, min(float(end), total))
        if right > left:
            rows.append((left, right))
    merged: list[tuple[float, float]] = []
    for start, end in sorted(rows):
        if merged and start <= merged[-1][1] + 0.05:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _gap_centers(spans: list[tuple[float, float]]) -> list[float]:
    """语音段之间的停顿中心（秒）。字幕断在这里最贴真实语速。"""
    centers = []
    for (_, end), (start, _) in zip(spans, spans[1:]):
        if start - end >= MIN_GAP_SEC:
            centers.append((end + start) / 2)
    return centers


def _assign_gaps(expected: list[float], gaps: list[float]) -> list[float | None]:
    """按时间顺序给每个边界挑一个停顿，保证不重复、不回头。

    不要求每个边界都有停顿：语块比停顿多（短句连读）是正常的，剩下的靠插值。
    """
    values: list[float | None] = []
    cursor = 0
    for value in expected:
        best = None
        for index in range(cursor, len(gaps)):
            gap = gaps[index]
            if gap > value + SNAP_WINDOW_SEC:
                break
            distance = abs(gap - value)
            if distance > SNAP_WINDOW_SEC:
                continue
            if best is None or distance < best[0]:
                best = (distance, index)
        if best is None:
            values.append(None)
        else:
            values.append(gaps[best[1]])
            cursor = best[1] + 1
    return values


def _fill_missing(values: list[float | None], weights: list[float],
                  total: float) -> None:
    """没分到停顿的边界：在左右已知边界之间按字宽比例插值。"""
    known = [index for index, value in enumerate(values) if value is not None]
    cumulative = _cumulative(weights)
    for index, value in enumerate(values):
        if value is not None:
            continue
        left = max((item for item in known if item < index), default=-1)
        right = min((item for item in known if item > index), default=len(values))
        left_time = 0.0 if left < 0 else values[left]
        right_time = total if right >= len(values) else values[right]
        left_weight = cumulative[left] if left >= 0 else 0.0
        right_weight = cumulative[right] if right < len(values) else sum(weights)
        share = (cumulative[index] - left_weight) / max(1e-9, right_weight - left_weight)
        values[index] = left_time + (right_time - left_time) * max(0.0, min(1.0, share))


def _cumulative(weights: list[float]) -> list[float]:
    done, rows = 0.0, []
    for weight in weights[:-1]:
        done += weight
        rows.append(done)
    return rows


def _monotonic(values: list[float | None], total: float) -> list[float]:
    """保证边界严格递增、不小于 MIN_ALIGNED_SEC、不越过 total。"""
    count = len(values)
    result: list[float] = []
    last = 0.0
    for index, value in enumerate(values):
        low = last + MIN_ALIGNED_SEC
        high = total - (count - index) * MIN_ALIGNED_SEC
        current = min(max(float(value or 0.0), low), high)
        result.append(current)
        last = current
    return [0.0, *result, total]


def _frames_to_sec(duration_frames: int, fps) -> float:
    rate = float(fps) if fps else 0.0
    return float(duration_frames or 0) / rate if rate > 0 else 0.0


def _lines_of_clauses(clauses: list[dict], total: int, fps) -> list[dict]:
    """按对齐后的语块时间切成字幕行；帧首尾相接，最后一行收在 total。"""
    rate = float(fps) if fps else 0.0
    lines, cursor = [], 0
    for index, clause in enumerate(clauses):
        if index == len(clauses) - 1:
            end = total
        else:
            end = max(cursor + 1, min(total, int(round(clause["end_sec"] * rate))))
        lines.append({"id": "", "text": clause["text"],
                      "start_frame": cursor, "end_frame": end})
        cursor = end
    return lines


def _lines_from(texts: list[str], total: int) -> list[dict]:
    """这些文字按显示宽度分完整段帧数；每段至少 1 帧，总和严格等于 total。

    帧数连每段一帧都不够（文案比时长还长）时返回空：宁可不排字幕，
    也不出 0 帧的行 —— 那种行在时间轴上等于不存在。
    """
    frames = _allocate_frames([display_width(text) for text in texts], total, 1)
    if frames is None:
        return []
    lines, cursor = [], 0
    for text, length in zip(texts, frames):
        lines.append({"id": "", "text": text,
                      "start_frame": cursor, "end_frame": cursor + length})
        cursor += length
    return lines


def _cues_of(text: str) -> list[str]:
    return [cue for _raw, clean in _clauses_of(text)
            for cue in split_text_to_cues(clean)]


def _within_width(lines: list[dict]) -> bool:
    return all(display_width(line["text"]) <= MAX_CUE_CELLS + _WIDTH_EPS
               for line in lines)
