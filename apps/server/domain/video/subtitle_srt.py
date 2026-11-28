"""SRT 字幕的解析与生成。

**为什么要它**：画面 OCR 读出来的字幕一定没有外部 SRT 准（漏字、错字、断句歪）。
用户手里常有剪映/ASR 导出的准确字幕，导入进来直接替换 OCR 结果，比修 OCR 省事得多。

这里的口径：
  · 时间轴内部一切用帧号（AGENTS §3.1），SRT 的毫秒只在导入/导出边界出现
  · 导入只换算时间，不改文字；重叠/超时长这类"成片里放不下"的情况裁剪并给 warning
  · 导出必须是标准 SRT，能被剪映/播放器直接打开
"""

import re
from dataclasses import dataclass

from ..subtitle.provenance import ORIGIN_IMPORTED
from ..timeline.timecode import frame_to_ms, ms_to_frame, parse_fps

#: SRT 时间轴行：`00:00:01,000 --> 00:00:03,000`。
#: 毫秒分隔符有写逗号的也有写点的，都认（实测两种文件都常见）。
TIMESTAMP = re.compile(r"(\d{1,3}):(\d{1,2}):(\d{1,2})[,.．](\d{1,3})")
SEQUENCE_LINE = re.compile(r"\d+")
HTML_TAG = re.compile(r"<[^>]*>")
BLANK_LINE = re.compile(r"\n[ \t]*\n")

#: 导入后的字幕行标记来源，前端/后续逻辑靠它区分"OCR 生的"和"用户导进来的"。
SOURCE_IMPORTED = "imported"


@dataclass(frozen=True)
class SrtCue:
    """SRT 里的一条字幕：毫秒起止 + 纯文字（可能多行）。"""

    start_ms: int
    end_ms: int
    text: str


def parse_srt(content: str) -> list[SrtCue]:
    """解析 SRT 文本 → 字幕条列表。

    坏块、时间轴行看不懂、结束时间不晚于开始时间都给中文 ValueError，
    消息带上是第几块、哪一行 —— 用户拿外部文件导入，报错必须让人能自己改。
    """
    text = str(content or "")
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = [block for block in BLANK_LINE.split(text.strip()) if block.strip()]

    cues: list[SrtCue] = []
    for number, block in enumerate(blocks, start=1):
        cue = _cue_of(block, number)
        if cue is not None:
            cues.append(cue)
    return cues


def cues_to_lines(cues: list[SrtCue], fps, duration_frames: int,
                  source: str = SOURCE_IMPORTED,
                  origin: str = ORIGIN_IMPORTED) -> tuple[list[dict], list[str]]:
    """字幕条 → 时间轴 `subtitles.lines`（帧号）。返回 (lines, warnings)。

    成片里放不下的地方要处理掉，否则渲染器会拦或者画面错位：
      · 结束时间超出成片 → 裁到成片结尾
      · 跟上一条重叠 → 裁成首尾相接
      · 裁完没有有效时长 → 跳过
    这些都会在 warnings 里说清楚，前端要显示给用户。

    source 决定行的来源标记：SRT 导入是 imported（历史工程里还可能有 asr，
    那是已下线的 ASR 校对留下的旧标记；两条链路的时间裁剪规则一样，共用这一个函数）。
    """
    rate = parse_fps(fps)
    lines: list[dict] = []
    warnings: list[str] = []
    last_end = 0

    for index, cue in enumerate(sorted(cues, key=lambda item: item.start_ms), start=1):
        start = max(0, ms_to_frame(cue.start_ms, rate))
        end = min(duration_frames, ms_to_frame(cue.end_ms, rate))
        if ms_to_frame(cue.end_ms, rate) > duration_frames:
            warnings.append(f"第 {index} 条字幕超出了成片时长，已裁到结尾")
        if start < last_end:
            warnings.append(f"第 {index} 条字幕和上一条重叠，已裁成首尾相接")
            start = last_end
        if start >= end:
            warnings.append(f"第 {index} 条字幕在成片里没有有效时长，已跳过")
            continue
        last_end = end
        lines.append({"id": f"se_{len(lines) + 1}", "start_frame": start,
                      "end_frame": end, "text": cue.text,
                      "origin": origin, "source": source})
    return lines, warnings


def lines_to_srt(lines: list[dict], fps) -> str:
    """时间轴 `subtitles.lines` → 标准 SRT 文本（空字幕返回空串）。"""
    rate = parse_fps(fps)
    ordered = sorted(lines, key=lambda row: int(row.get("start_frame", 0)))
    blocks: list[str] = []

    for index, row in enumerate(ordered, start=1):
        start = frame_to_ms(int(row.get("start_frame", 0)), rate)
        end = frame_to_ms(int(row.get("end_frame", 0)), rate)
        text = str(row.get("text", "")).strip()
        blocks.append(f"{index}\n{format_ms(start)} --> {format_ms(end)}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def format_ms(ms: int) -> str:
    """毫秒 → SRT 的 `HH:MM:SS,mmm`。"""
    value = max(0, int(ms))
    hours, rest = divmod(value, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _cue_of(block: str, number: int) -> SrtCue | None:
    """解析一个字幕块；纯空文本（比如只有样式标签）返回 None 跳过。"""
    rows = [row.strip() for row in block.split("\n")]
    rows = [row for row in rows if row]
    if not rows:
        return None
    if SEQUENCE_LINE.fullmatch(rows[0]):
        rows = rows[1:]
    if not rows:
        raise ValueError(f"第 {number} 个字幕块缺少时间轴行")

    start_ms, end_ms = _parse_time_row(rows[0], number)
    if end_ms <= start_ms:
        raise ValueError(
            f"第 {number} 个字幕块的结束时间不晚于开始时间：{rows[0]}")
    text = _clean_text("\n".join(rows[1:]))
    if not text:
        return None
    return SrtCue(start_ms=start_ms, end_ms=end_ms, text=text)


def _parse_time_row(row: str, number: int) -> tuple[int, int]:
    """`开始 --> 结束` 这一行 → 两个毫秒值。"""
    halves = row.split("-->")
    times = [_parse_timestamp(part) for part in halves] if len(halves) == 2 else []
    if len(times) != 2 or None in times:
        raise ValueError(
            f"第 {number} 个字幕块的时间轴行看不懂：{row}"
            f"（要写成 00:00:01,000 --> 00:00:03,000）")
    return times[0], times[1]


def _parse_timestamp(text: str) -> int | None:
    """时间戳 → 毫秒。找不到就返回 None（交给调用方报人话）。"""
    match = TIMESTAMP.search(text)
    if not match:
        return None
    hours, minutes, seconds, fraction = match.groups()
    millis = int(fraction.ljust(3, "0"))
    return ((int(hours) * 3600 + int(minutes) * 60 + int(seconds)) * 1000 + millis)


def _clean_text(raw: str) -> str:
    """去掉 `<i>`/`<b>`/`<font ...>` 这类简单标签，只留纯文字。"""
    return HTML_TAG.sub("", raw).strip()
