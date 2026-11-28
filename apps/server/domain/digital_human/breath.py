"""气口计划：把 Silero VAD 的语音段换算成可删除的停顿区间。

纯逻辑，不读音频、不跑 ffmpeg。内部统一用毫秒整数，API 再转秒。
"""

from dataclasses import dataclass

MODES = {
    "light": {"long_gap_ms": 300, "keep_gap_ms": 150, "edge_keep_ms": 60},
    "normal": {"long_gap_ms": 220, "keep_gap_ms": 100, "edge_keep_ms": 40},
    "strong": {"long_gap_ms": 150, "keep_gap_ms": 60, "edge_keep_ms": 30},
}
DEFAULT_MODE = "normal"
#: 剪切结束前留一点，避免把下一句话的第一个字切掉。
TAIL_GUARD_MS = 40


@dataclass(frozen=True)
class SpeechSpan:
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class BreathCut:
    start_ms: int
    end_ms: int
    original_gap_ms: int
    keep_gap_ms: int

    @property
    def length_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(frozen=True)
class BreathPlan:
    total_ms: int
    cuts: tuple[BreathCut, ...]

    @property
    def processed_ms(self) -> int:
        return max(0, self.total_ms - sum(cut.length_ms for cut in self.cuts))

    @property
    def saved_ms(self) -> int:
        return self.total_ms - self.processed_ms


def mode_config(mode: str) -> dict:
    return MODES.get(str(mode or ""), MODES[DEFAULT_MODE])


def plan_breath(spans: list[SpeechSpan], total_ms: int,
                mode: str = DEFAULT_MODE) -> BreathPlan:
    """只剪语音之间的长停顿；没检测到语音时原样保留，避免误删整条音频。"""
    total_ms = max(0, int(total_ms))
    cleaned = _clean_spans(spans, total_ms)
    if not cleaned:
        return BreathPlan(total_ms, ())
    config = mode_config(mode)
    cuts: list[BreathCut] = []
    first, last = cleaned[0], cleaned[-1]
    _add_edge_cut(cuts, 0, first.start_ms - config["edge_keep_ms"],
                  first.start_ms, config["edge_keep_ms"])
    for previous, current in zip(cleaned, cleaned[1:]):
        gap = current.start_ms - previous.end_ms
        if gap > config["long_gap_ms"]:
            cut_start = previous.end_ms + config["keep_gap_ms"]
            cut_end = current.start_ms - TAIL_GUARD_MS
            if cut_end > cut_start:
                cuts.append(BreathCut(cut_start, cut_end, gap,
                                      config["keep_gap_ms"]))
    _add_edge_cut(cuts, last.end_ms + config["edge_keep_ms"], total_ms,
                  total_ms - last.end_ms, config["edge_keep_ms"])
    return BreathPlan(total_ms, tuple(_merge_cuts(cuts)))


def _clean_spans(spans: list[SpeechSpan], total_ms: int) -> list[SpeechSpan]:
    rows: list[SpeechSpan] = []
    for span in spans:
        start = max(0, min(int(span.start_ms), total_ms))
        end = max(start, min(int(span.end_ms), total_ms))
        if end > start:
            rows.append(SpeechSpan(start, end))
    rows.sort(key=lambda item: item.start_ms)
    merged: list[SpeechSpan] = []
    for row in rows:
        if merged and row.start_ms <= merged[-1].end_ms + 50:
            previous = merged[-1]
            merged[-1] = SpeechSpan(previous.start_ms, max(previous.end_ms, row.end_ms))
        else:
            merged.append(row)
    return merged


def _add_edge_cut(cuts: list[BreathCut], start: int, end: int,
                  gap: int, keep: int) -> None:
    start, end = max(0, int(start)), max(0, int(end))
    if end - start <= 0:
        return
    cuts.append(BreathCut(start, end, max(0, int(gap)), keep))


def _merge_cuts(cuts: list[BreathCut]) -> list[BreathCut]:
    merged: list[BreathCut] = []
    for cut in sorted(cuts, key=lambda item: item.start_ms):
        if merged and cut.start_ms <= merged[-1].end_ms:
            previous = merged[-1]
            merged[-1] = BreathCut(previous.start_ms, max(previous.end_ms, cut.end_ms),
                                   previous.original_gap_ms, previous.keep_gap_ms)
        else:
            merged.append(cut)
    return merged
