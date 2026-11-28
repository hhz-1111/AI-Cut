"""把一块原片空镜切成若干条素材片。

外边界一帧不动；块内切点按优先级找：
  1. 镜头边界（同一块里原片切了镜，就按镜头切 —— 画面换了才换素材）；
  2. 句子边界（模型分组后的句子，只回下标、不改字）；
  3. 上屏行边界（整块只有一句话横跨时，只能退到行边界）；
  4. 按帧均分（上面都凑不出"每条 2~4.5 秒"时用，内部切换点不必落字幕边界）。

为什么镜头优先：用户要的是"画面换了才切"（doc-A B2/B4）。句子边界语义上更连贯，
但一块原片空镜本来就可能横跨两个镜头；在镜头边界切，两条素材片各接一段画面。
只有镜头边界凑不出合法条数（每条 2~4.5 秒）时才退回句子边界。

为什么允许均分：块内字幕是整块连续生成的，内部切换点**不会切字幕**；
用户的首要要求是"空镜不能一闪而过、每条 ≥2 秒"，一闪而过比切在句子中间更糟。

为什么条数不封顶 3 条（2026-11-20 修）：旧的"8 秒以上固定切 3 条"会让 14 秒的长块
每条 4.8 秒，超过用户要的 4.5 秒上限。现在长块按 `ceil(秒 / 4.5)` 条切（14.37s → 4 条
各约 3.6s），硬约束永远是 2.0 ≤ 每条 ≤ 4.5 秒。

纯函数：只吃 `StyleUnit` / `Caption` / 检测块，不碰文件、不调模型。
"""

import math
from itertools import combinations

from ..limits import BROLL_MAX_SEC
from .script import JOINER
from .sentences import group_sentences
from .style import StyleUnit

#: 一条素材片的目标时长，以及放不下的下限（低于 2 秒就并进邻条）。
PIECE_MIN_SEC = 2.0
PIECE_TARGET_SEC = 4.0
#: 单条素材片的硬上限：超过 4.5 秒观众会走神（用户验收口径）。边界切法切不出更短的，就退回按帧均分。
#: 数只有一份：`domain/limits.py` 的 BROLL_MAX_SEC，配置 `broll_max_sec` 同口径。
PIECE_MAX_SEC = BROLL_MAX_SEC
#: 块时长分档：<4 秒 1 条；4~8 秒 2 条；8~13.5 秒 3 条；更长按 ceil(秒/4.5) 条。
BLOCK_SINGLE_SEC = 4.0
BLOCK_TRIPLE_SEC = 8.0


def split_blocks(units: list[StyleUnit], captions, fps: float, intervals,
                 grouper=None) -> tuple[list[StyleUnit], dict[int, int]]:
    """每块原片空镜 → 若干条素材片（跨镜头切，带原片块字段）。"""
    sentences = group_sentences(captions, fps, grouper)
    # units 是 `plan.units_from_detection` 按原片镜头边界切好的配镜单元，
    # 所以单元起点就是镜头起点 —— 不用再把 detection 传进这一层。
    shot_starts = sorted({int(unit.start_frame) for unit in units})
    result: list[StyleUnit] = []
    count_of: dict[int, int] = {}
    for block_start, block_end in _blocks_of(intervals):
        bounds = ([block_start]
                  + _cuts_of(sentences, captions, block_start, block_end, fps,
                             shot_starts)
                  + [block_end])
        for piece_start, piece_end in zip(bounds, bounds[1:]):
            piece = _piece_unit(units, sentences, piece_start, piece_end,
                                block_start, block_end)
            result.append(piece)
            count_of[piece.start_frame] = piece.sentence_count
    return result, count_of


def _blocks_of(intervals) -> list[tuple[int, int]]:
    """检测块 → [(起帧, 止帧)]，丢掉长度为 0 的。外边界原样用，不吸句、不扩缩。"""
    return [(int(item.start_frame), int(item.end_frame)) for item in intervals
            if int(item.end_frame) > int(item.start_frame)]


def _cuts_of(sentences, captions, start_frame: int, end_frame: int,
             fps: float, shot_starts=()) -> list[int]:
    """块内切点：镜头边界 → 句子边界 → 上屏行边界 → 按帧均分（最后手段）。"""
    shot_cuts = _frames_in(shot_starts, start_frame, end_frame)
    sentence_starts = _starts_in(sentences, start_frame, end_frame)
    line_starts = _starts_in(captions, start_frame, end_frame)
    target = _target_pieces(end_frame - start_frame, fps)
    if target <= 1:
        return []
    min_frames = max(1, round(PIECE_MIN_SEC * fps))
    max_frames = max(min_frames, round(PIECE_TARGET_SEC * fps))
    # 取整用 floor：135 帧 @29.97fps 其实已经 4.504 秒，不能算"≤4.5 秒"
    hard_max = max(min_frames, int(PIECE_MAX_SEC * fps))

    # 先尽量切到目标条数：同一条数下镜头边界优先，其次句子边界、上屏行边界；
    # 镜头边界能切出合法条数就不要退回句子切。都切不到再少切一条。
    for count in range(target, 1, -1):
        for candidates in (shot_cuts, sentence_starts, line_starts):
            cuts = _best_cuts(start_frame, end_frame, candidates, count,
                              min_frames, max_frames, hard_max)
            if cuts:
                return cuts
    return _even_cuts(start_frame, end_frame, target, min_frames, hard_max)


def _even_cuts(start_frame: int, end_frame: int, target: int,
               min_frames: int, hard_max: int) -> list[int]:
    """按帧均分（各 1/n，取整），保证每条不短于 2 秒、不长于 4.5 秒；做不到就不切。"""
    total = end_frame - start_frame
    for count in range(target, 1, -1):
        if total < count * min_frames:
            continue
        cuts = [start_frame + round(total * index / count)
                for index in range(1, count)]
        lengths = _lengths(start_frame, end_frame, cuts)
        if min(lengths) >= min_frames and max(lengths) <= hard_max:
            return cuts
    return []


def _starts_in(items, start_frame: int, end_frame: int) -> list[int]:
    """落在块内部的起点（块首块尾不算切点）。

    没字的行不算边界：那阵子屏幕上本来就没字幕，在它上面切没有语义依据。
    """
    return sorted({int(item.start_frame) for item in items
                   if _has_text(item)
                   and start_frame < int(item.start_frame) < end_frame})


def _frames_in(frames, start_frame: int, end_frame: int) -> list[int]:
    """落在块内部的帧号（块首块尾不算切点）。

    镜头边界不需要"这一帧有字幕"这个条件 —— 画面换了就是换了。
    """
    return sorted({int(frame) for frame in frames
                   if start_frame < int(frame) < end_frame})


def _has_text(item) -> bool:
    return bool(str(getattr(item, "text", "") or "").strip())


def _target_pieces(frames: int, fps: float) -> int:
    """块时长 → 切几条：<4 秒 1 条；4~8 秒 2 条；8~13.5 秒 3 条；更长按 ceil(秒/4.5) 条。

    条数还要兜住"帧率取整"：一条最多 floor(4.5×fps) 帧，超过就得再加一条
    （29.97fps 下 13.48 秒的块，3 条每条 135 帧其实已经 4.5秒+，必须切 4 条）。
    """
    if fps <= 0 or frames <= 0:
        return 1
    seconds = frames / fps
    if seconds < BLOCK_SINGLE_SEC:
        return 1
    if seconds <= BLOCK_TRIPLE_SEC:
        target = 2
    elif seconds <= 3 * PIECE_MAX_SEC:
        target = 3
    else:
        target = math.ceil(seconds / PIECE_MAX_SEC)
    hard_max = max(1, int(PIECE_MAX_SEC * fps))
    return max(target, math.ceil(frames / hard_max))


def _best_cuts(start_frame: int, end_frame: int, candidates: list[int],
               count: int, min_frames: int, max_frames: int,
               hard_max: int) -> list[int]:
    """从候选里挑 count-1 个切点：每条 ≥2 秒、≤4.5 秒，尽量贴着 2~4 秒的均分。"""
    ideal = (end_frame - start_frame) / count
    best: tuple[int, ...] | None = None
    best_score: float | None = None
    for cuts in combinations(candidates, count - 1):
        lengths = _lengths(start_frame, end_frame, cuts)
        if min(lengths) < min_frames or max(lengths) > hard_max:
            continue
        score = sum(abs(length - ideal) for length in lengths)
        # 目标上限只是"更偏好"：整块本来就超过 4×条数 时（比如 13.5 秒切 3 条）
        # 每条 4.5 秒是必然的，这里的罚分只用于在同样可行的切法里挑更短的。
        score += sum(max(0, length - max_frames) for length in lengths) * 0.5
        if best_score is None or score < best_score:
            best, best_score = cuts, score
    return list(best) if best else []


def _lengths(start_frame: int, end_frame: int, cuts) -> list[int]:
    bounds = (start_frame,) + tuple(cuts) + (end_frame,)
    return [right - left for left, right in zip(bounds, bounds[1:])]


def _piece_unit(units: list[StyleUnit], sentences, start_frame: int,
                end_frame: int, block_start: int, block_end: int) -> StyleUnit:
    """一条素材片：继承"覆盖帧数最多的那个镜头"的画面描述和原片大类。

    切点允许落在镜头边界上，也可能落在句子/均分位置上 —— 一条素材片因此可能横跨
    两个镜头。以前取"起点所在镜头"，等于静默选了左边那镜，跨镜头的片描述的其实是
    另一镜的画面（doc-A B4：画面描述取错会让后面的检索被污染）。

    `sentence_count` 数的是"这条素材片里出现过几句"（跨分界的句子两边各算一次，
    给人看"这段压了几句"，不用于任何硬校验）。
    """
    inside = [sentence for sentence in sentences
              if sentence.start_frame < end_frame and start_frame < sentence.end_frame]
    base = _widest_unit(units, start_frame, end_frame)
    return StyleUnit(
        text=JOINER.join(sentence.text for sentence in inside if sentence.text),
        scene=base.scene if base else "",
        strategy=base.strategy if base else "",
        intents=base.intents if base else (),
        frames=max(1, end_frame - start_frame),
        start_frame=start_frame,
        block_start_frame=block_start,
        block_end_frame=block_end,
        sentence_count=len(inside),
        required_category=base.required_category if base else "",
        candidate_categories=base.candidate_categories if base else (),
    )


def _widest_unit(units: list[StyleUnit], start_frame: int,
                 end_frame: int) -> StyleUnit | None:
    """覆盖这条素材片帧数最多的 unit；一样多取起点更早的那个（结果稳定）。"""
    covering = [unit for unit in units
                if unit.start_frame < end_frame and start_frame < unit.end_frame]
    if not covering:
        return _unit_covering(units, start_frame)
    return max(covering, key=lambda unit: (
        min(unit.end_frame, end_frame) - max(unit.start_frame, start_frame),
        -unit.start_frame))


def _unit_covering(units: list[StyleUnit], frame: int) -> StyleUnit | None:
    for unit in units:
        if unit.start_frame <= frame < unit.end_frame:
            return unit
    return units[0] if units else None
