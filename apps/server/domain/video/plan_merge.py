"""把配镜计划里相邻太短的空镜段并成一段（剪辑思维：别三秒切三刀）。

从 `plan.py` 拆出来：那边是"计划的结构和字段"，这里是"计划的合并规则"，
两件事各有各的改动理由；而且 `plan.py` 已经到了 400 行硬上限，再往里加就超了。
旧调用方一直从 `plan` 导入这些名字，`plan.py` 里保留转出，不改调用方。
"""

from ..limits import BROLL_MAX_SEC
from ..render.models import MAX_LOOP_TIMES
from .beats import SegmentConfig

#: 自动配镜的段最短/最长（秒）。太短一闪而过，太长观众会走神。
#: 最长和 pieces 的单条上限同源（`limits.BROLL_MAX_SEC`），配置 `broll_max_sec` 同口径。
DEFAULT_MIN_SEGMENT_SEC = 1.2
DEFAULT_MAX_SEGMENT_SEC = BROLL_MAX_SEC


def merge_short_segments(plan: dict, min_sec: float = DEFAULT_MIN_SEGMENT_SEC,
                         max_sec: float = DEFAULT_MAX_SEGMENT_SEC,
                         config: SegmentConfig | None = None) -> dict:
    """把相邻太短的空镜段并成一段（剪辑思维：别三秒切三刀）。

    只在两段首尾相接、属于同一空镜块、**原片大类（strategy）相同**、至少一段短于
    min_sec、且合并后不超过 max_sec 时合并；
    合并后素材取较长那段，pieces 收成一条（素材不够长渲染器会自动循环）。
    幂等：已经合过的计划再跑一次不会变。

    `config.mode == "sentence"` 时多一条约束：**句数**。只有"时长短"或"没有字幕行"的段
    才并，且合并后不超过 hard_max_lines；老计划快照没有 `lines` 字段时退回按秒的旧规则。
    """
    fps = float(plan.get("fps") or 30)
    segments = list(plan.get("segments") or [])
    if not segments:
        return plan
    min_frames = max(1, round(min_sec * fps))
    max_frames = max(min_frames, round(max_sec * fps))
    merged: list[dict] = []
    for raw in segments:
        current = dict(raw)
        if merged and _should_merge(merged[-1], current, min_frames, max_frames, config):
            merged[-1] = _merge_two(merged[-1], current, fps)
            continue
        merged.append(current)
    result = dict(plan)
    result["segments"] = merged
    return result


def _should_merge(left: dict, right: dict, min_frames: int, max_frames: int,
                  config: SegmentConfig | None = None) -> bool:
    if int(left.get("end_frame", 0)) != int(right.get("start_frame", 0)):
        return False
    # 不同空镜块之间绝不合并：块外边界一帧不动，合并会把两块之间的原片口播盖掉。
    if _block_span(left) != _block_span(right):
        return False
    # 两段的原片大类不同绝不合并：一段"对着手机练习"、一段"室外走路背影"并成一段，
    # 成片里就得用一条素材同时糊住两种画面 —— 探针实测过这种误合并（doc-A B4）。
    if _strategy_of(left) != _strategy_of(right):
        return False
    if int(_frames(left)) + int(_frames(right)) > max_frames:
        return False
    short = _frames(left) < min_frames or _frames(right) < min_frames
    if config is None or config.mode != "sentence":
        return short
    lines = _lines_pair(left, right)
    if lines is None:
        return short
    left_lines, right_lines = lines
    few = left_lines < config.min_lines or right_lines < config.min_lines
    if not (short or few):
        return False
    return left_lines + right_lines <= config.hard_max_lines


def _strategy_of(segment: dict) -> str:
    """这一段的原片大类（strategy）；老计划没有这个字段就返回空串（保持老行为）。"""
    return str(segment.get("strategy") or "").strip()


def _lines_pair(left: dict, right: dict) -> tuple[int, int] | None:
    """两段的句数；老计划缺字段时返回 None（退回按秒的旧规则）。"""
    if "lines" not in left or "lines" not in right:
        return None
    return int(left.get("lines") or 0), int(right.get("lines") or 0)


def _block_span(segment: dict) -> tuple[int, int] | None:
    """段所属空镜块；老计划没有块字段返回 None（按老行为合并）。"""
    start = int(segment.get("block_start_frame") or 0)
    end = int(segment.get("block_end_frame") or 0)
    return (start, end) if start or end else None


def _frames(segment: dict) -> int:
    return int(segment.get("end_frame", 0)) - int(segment.get("start_frame", 0))


def _merge_two(left: dict, right: dict, fps: float) -> dict:
    longer = left if _frames(left) >= _frames(right) else right
    result = dict(longer)
    result["start_frame"] = int(left["start_frame"])
    result["end_frame"] = int(right["end_frame"])
    result["script"] = _join_text(left.get("script"), right.get("script"))
    result["scene"] = _join_text(left.get("scene"), right.get("scene"), "；")
    result["pieces"] = _collapse_pieces(left, right, fps)
    result["merged_from"] = (list(left.get("merged_from") or [left["start_frame"]])
                             + list(right.get("merged_from") or [right["start_frame"]]))
    if "spans_units" in left or "spans_units" in right:
        # 两段是首尾相接的，它们的镜头集合最多共用一个跨切点的镜头；取并集就够。
        result["spans_units"] = sorted(
            {int(frame) for frame in list(left.get("spans_units") or [])}
            | {int(frame) for frame in list(right.get("spans_units") or [])})
    if "lines" in left or "lines" in right:
        result["lines"] = int(left.get("lines") or 0) + int(right.get("lines") or 0)
        result["sentences"] = result["lines"]
    if note := "；".join(part for part in (left.get("note"), right.get("note")) if part):
        result["note"] = note
    _set_span(result, fps)
    return result


def _join_text(first, second, sep: str = "，") -> str:
    """合并文案。后一段已经包含在前一段里就不重复（同一句被切两段时很常见）。"""
    left = str(first or "").strip()
    right = str(second or "").strip()
    if not left:
        return right
    if not right:
        return left
    if right in left:
        return left
    if left in right:
        return right
    return f"{left}{sep}{right}"


def _collapse_pieces(left: dict, right: dict, fps: float) -> list[dict]:
    """把两段的 pieces 并成一条；素材太短、硬循环会露馅时保留多片。"""
    pieces = list(left.get("pieces") or []) + list(right.get("pieces") or [])
    if not pieces:
        return []
    longest = max(pieces, key=lambda item: _piece_frames(item))
    if _frames(left) + _frames(right) > _piece_frames(longest) * (MAX_LOOP_TIMES + 1):
        return pieces
    collapsed = dict(longest)
    collapsed["start_frame"] = int(left["start_frame"])
    collapsed["end_frame"] = int(right["end_frame"])
    collapsed["src_in_frame"] = int(longest.get("src_in_frame", 0))
    _set_span(collapsed, fps, keys=("start_sec", "end_sec"))
    return [collapsed]


def _piece_frames(piece: dict) -> int:
    return int(piece.get("end_frame", 0)) - int(piece.get("start_frame", 0))


def _set_span(item: dict, fps: float, keys=("start_sec", "end_sec", "duration_sec")) -> None:
    start = int(item["start_frame"])
    end = int(item["end_frame"])
    if "start_sec" in keys:
        item["start_sec"] = round(start / fps, 2)
    if "end_sec" in keys:
        item["end_sec"] = round(end / fps, 2)
    if "duration_sec" in keys:
        item["duration_sec"] = round((end - start) / fps, 2)
