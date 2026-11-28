"""长字幕断句重排：把一行按上屏宽度拆成多条 cue。

**为什么放后端**：生成替换段字幕（`subtitle_plan.subtitle_lines`）和手动点
"断句重排"必须是同一套规则。放前端的话两边迟早走样 —— 自动生成出来的字幕宽度、
时间分配跟手动重排出来的不一致，用户会以为是两个 bug。

这是纯函数：不碰时间轴、素材、文件，给定 lines + fps 就能单独测。

宽度口径（跟编辑器的上屏预览一致）：
  · 中文/全角字符 1 格，拉丁/数字/空格 = 16/42 格
  · 一行最多 16 格，纯英文约 42 个字符
优先级：句末标点 > 逗号/分号/冒号/顿号 > 词边界提示 > 空格 > 最大格数硬切
（硬切也不能丢字）。词边界提示由前端 `Intl.Segmenter` 提供（浏览器才有中文分词），
后端只当"优先断点"，不是强约束 —— 没传或提示不合法就完全按老规则走。
时间：按每段显示宽度比例分原行总帧数，总时长不变、首尾相接。
"""

import math
import re

#: 一行最多多少个全角格（中文 16 格 ≈ 英文 42 字符）。
MAX_CUE_CELLS = 16
LATIN_CELL_WIDTH = MAX_CUE_CELLS / 42
#: 每段至少多少格。太短的字幕看一眼就没了。
MIN_CUE_CELLS = 6
#: 每段至少多少帧（30fps 下 6 帧 ≈ 0.2 秒）；帧率更高时按比例放大。
MIN_REFLOW_FRAMES = 6

SENTENCE_END_CHARS = "。！？!?…"
CLAUSE_CHARS = "，,；;：:、"
#: 跟在数字后面不能断开的单位（"10个" 不能拆成 "10" / "个"）。
UNIT_CHARS = "个秒分时天周月年元块次组页张条第克斤米度岁帧%"
OPEN_BRACKETS = "（([【「『“"
CLOSE_BRACKETS = "）)]】」』”"

CJK_PATTERN = re.compile(
    "[\u1100-\u11FF\u2E80-\u2EFF\u3000-\u303F\u3040-\u30FF\u3400-\u4DBF"
    "\u4E00-\u9FFF\uAC00-\uD7AF\uF900-\uFAFF\uFE30-\uFE4F\uFF00-\uFFEF]")
LATIN_OR_DIGIT = re.compile(r"[A-Za-z0-9]")
DIGIT = re.compile(r"\d")

# 浮点累加会让"42 个英文字符"差一丁点超过 16 格，比较时给个容差
_EPS = 1e-9


def display_width(text: str) -> float:
    """一行文字的显示格数。中文/全角 1 格，英文/数字/空格 16/42 格。"""
    return sum(cell_width_of(char) for char in text)


def cell_width_of(char: str) -> float:
    return 1.0 if CJK_PATTERN.match(char) else LATIN_CELL_WIDTH


def split_text_to_cues(text: str, word_cuts: list[int] | None = None) -> list[str]:
    """把一行文字按上屏宽度切开；不需要切时返回 [原文]。

    word_cuts 是这一行文字的**词边界字符下标**（前端 Intl.Segmenter 给的提示），
    只作为优先断点：落在窗口里就优先用它，没有/不合法就退回标点/空格/硬切。
    """
    if display_width(text) <= MAX_CUE_CELLS + _EPS:
        return [text]

    inside = _bracket_inside_map(text)
    hints = _word_cut_positions(word_cuts, len(text))
    cues: list[str] = []
    start = 0
    while display_width(text[start:]) > MAX_CUE_CELLS + _EPS:
        cut = _choose_cut(text, start, inside, hints)
        if cut <= start:
            break
        cues.append(text[start:cut])
        start = cut
    if start < len(text):
        cues.append(text[start:])
    return cues


def reflow_lines(lines: list[dict], fps=30,
                 word_cuts: list[list[int]] | None = None
                 ) -> tuple[list[dict], bool]:
    """把超长字幕行拆成适合上屏的 cue，返回 (lines, changed)。

    没有一行需要拆时 changed=False，并**原样返回传入的列表对象**
    （调用方可以用 `result is lines` 判断"什么都没动"）。
    每段保留原行的所有字段；首段沿用原 id，新段 id 是 `sr_<n>`（全局唯一）。

    word_cuts：按 lines 顺序的"词边界提示"，每个内层是那一行的字符下标。
    不是强约束 —— 只影响断点优先级；越界/非法值一律忽略，不传就跟以前完全一样。
    生成链路（subtitle_lines）不传它，手动重排才由前端带上。
    """
    min_frames = _min_frames(fps)
    used = {str(line.get("id", "")) for line in lines}
    result: list[dict] = []
    changed = False

    for index, line in enumerate(lines):
        pieces = _reflow_line(line, min_frames, used, _hints_of(word_cuts, index))
        if pieces is None:
            result.append(line)
            continue
        changed = True
        result += pieces
    return (result, True) if changed else (lines, False)


def _hints_of(word_cuts, index: int):
    """取第 index 行的词边界提示；结构不对/不够长就当没有。"""
    if not isinstance(word_cuts, list) or index >= len(word_cuts):
        return None
    return word_cuts[index]


def _word_cut_positions(raw, length: int) -> set[int]:
    """过滤词边界提示：只留 0 < idx < len 的整数，脏数据直接忽略。"""
    if not isinstance(raw, list):
        return set()
    return {index for index in raw if type(index) is int and 0 < index < length}


def _min_frames(fps) -> int:
    """每段最少帧数：max(6, round(fps*0.2))。用四舍五入（不是银行家舍入）。"""
    return max(MIN_REFLOW_FRAMES, int(math.floor(float(fps) * 0.2 + 0.5)))


def _reflow_line(line: dict, min_frames: int, used: set[str],
                 word_cuts: list[int] | None = None) -> list[dict] | None:
    """拆一行；不用拆/时间不够拆时返回 None（保持原行）。"""
    cues = split_text_to_cues(str(line.get("text", "")), word_cuts)
    if len(cues) <= 1:
        return None

    start, end = int(line["start_frame"]), int(line["end_frame"])
    frames = _allocate_frames([display_width(cue) for cue in cues],
                              end - start, min_frames)
    if frames is None:
        return None

    pieces: list[dict] = []
    cursor = start
    original_id = str(line.get("id", ""))
    for index, cue in enumerate(cues):
        # 首段沿用原 id；没有 id（手写/脏数据）时也发一个 sr_ 编号，保证唯一
        piece_id = original_id if index == 0 and original_id else _new_id(used)
        used.add(piece_id)
        pieces.append({**line, "id": piece_id, "text": cue,
                       "start_frame": cursor, "end_frame": cursor + frames[index]})
        cursor += frames[index]
    return pieces


def _new_id(used: set[str]) -> str:
    """下一个没被占用的 `sr_<n>`。纯自增，同一份输入结果稳定（方便测试）。"""
    counter = 1
    while f"sr_{counter}" in used:
        counter += 1
    return f"sr_{counter}"


def _allocate_frames(weights: list[float], total: int,
                     min_frames: int) -> list[int] | None:
    """按显示宽度比例分帧；每段不低于 min_frames，总和严格等于 total。"""
    if not weights or total < len(weights) * min_frames:
        return None
    weight_sum = sum(weights)
    if weight_sum <= 0:
        return None

    ideals = [total * weight / weight_sum for weight in weights]
    frames = [max(min_frames, int(math.floor(ideal))) for ideal in ideals]
    assigned = sum(frames)
    while assigned < total:
        frames[_most_behind(ideals, frames)] += 1
        assigned += 1
    while assigned > total:
        index = _largest_above(frames, min_frames)
        if index < 0:
            return None
        frames[index] -= 1
        assigned -= 1
    return frames


def _most_behind(ideals: list[float], frames: list[int]) -> int:
    """最"欠账"的一段：理想帧数减实际帧数最大。多出来的帧先补给它。"""
    index, gap = 0, -math.inf
    for cursor, ideal in enumerate(ideals):
        current = ideal - frames[cursor]
        if current > gap:
            index, gap = cursor, current
    return index


def _largest_above(frames: list[int], min_frames: int) -> int:
    """帧数最多、且还能再减的一段。"""
    index, largest = -1, min_frames
    for cursor, value in enumerate(frames):
        if value > largest:
            index, largest = cursor, value
    return index


def _choose_cut(text: str, start: int, inside: list[bool],
                hints: set[int]) -> int:
    """在 [start, start+16格] 里挑最适合断句的位置。"""
    max_pos = start + 1
    width = 0.0
    for pos in range(start, len(text)):
        width += cell_width_of(text[pos])
        if width > MAX_CUE_CELLS + _EPS:
            break
        max_pos = pos + 1

    min_pos = _min_pos(text, start, max_pos)
    best, best_score = -1, -1
    for pos in range(max(min_pos, start + 1), max_pos + 1):
        if pos >= len(text) or _is_bad_cut(text, pos, inside):
            continue
        score = _break_score(text, pos, hints)
        if score > best_score or (score == best_score and pos > best):
            best, best_score = pos, score
    # 找不到合法切点（比如整行没有空格且都是英文）就按最大格数硬切，保证不丢字
    return best if best > start else max_pos


def _min_pos(text: str, start: int, max_pos: int) -> int:
    """最早能切的位置：至少攒够 MIN_CUE_CELLS 格。"""
    width = 0.0
    for pos in range(start, max_pos):
        width += cell_width_of(text[pos])
        if width >= MIN_CUE_CELLS - _EPS:
            return pos + 1
    return start + 1


def _break_score(text: str, pos: int, hints: set[int]) -> int:
    """这个切点有多适合断：句末 4 > 逗号类 3 > 词边界提示 2 > 空格 1 > 其它 0。

    分值只是相对优先级；没有提示时 4/3/1 的先后跟以前完全一样。
    """
    left = text[pos - 1]
    if left in SENTENCE_END_CHARS:
        return 4
    if left in CLAUSE_CHARS:
        return 3
    if pos in hints:
        return 2
    if left == " ":
        return 1
    return 0


def _is_bad_cut(text: str, pos: int, inside: list[bool]) -> bool:
    """不能切的位置：括号/引号内部、数字+单位之间、英文单词中间、数字中间。"""
    if pos <= 0 or pos >= len(text) or inside[pos]:
        return True
    left, right = text[pos - 1], text[pos]
    if DIGIT.match(left):
        if DIGIT.match(right) or right in UNIT_CHARS:
            return True
        if right in ".," and pos + 1 < len(text) and DIGIT.match(text[pos + 1]):
            return True
    return bool(LATIN_OR_DIGIT.match(left) and LATIN_OR_DIGIT.match(right))


def _bracket_inside_map(text: str) -> list[bool]:
    """每个位置是否在括号/引号内部（切在那里会把括号拆开）。"""
    inside: list[bool] = []
    depth = 0
    for char in text:
        inside.append(depth > 0)
        if char in OPEN_BRACKETS:
            depth += 1
        elif char in CLOSE_BRACKETS:
            depth = max(0, depth - 1)
    inside.append(depth > 0)
    return inside
