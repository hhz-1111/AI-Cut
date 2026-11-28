"""空镜移动/拉伸时，字幕跟着空镜一起动（follow 模式）。

用户 2026-11-22 拍板：字幕属于被空镜盖住的段 —— 空镜整段搬家，字幕跟着平移；
拉长补行、缩短夹紧、区间没了行也删。和 retime 的关键差别：夹完变短的行**不删**
（文字优先）；没文案时也不给新区间补空行。

单独一个文件：这里只回答一个问题 ——「已有字幕行怎么跟着空镜几何走」。
文案生成、任务单、合成一条轨那些在 `subtitle_plan`，别把两件事塞回同一个模块。
"""

from .range_coverage import added_coverage, covered_by_ranges
from .script import VideoScript
from .subtitle_plan import merge_lines, subtitle_lines, uncovered_ranges


def follow_lines(lines: list[dict], old_ranges: list[tuple[int, int]],
                 new_ranges: list[tuple[int, int]],
                 script: VideoScript | None = None, fps=30) -> list[dict]:
    """空镜动，字幕跟着动：平移就平移，拉长补行、缩短夹紧、区间没了行也删。

    和 retime 的关键差别：夹完变短的行**不删**（用户要文字不丢）；没文案时
    也不给新区间补空行。平移和删除靠"新区间还有没有没对上的空位"区分：
    有就按平移配过去，没有就是这段被删了（编辑器里移动/删除都是整段换位置）。

    补行只补「这次新盖住的画面」（new 相对 old 新增的覆盖段）：旧区间里
    用户删出来的缝不补，否则删掉的字幕会被按源片文案复活（审计 BUG-4）。
    """
    old = sorted((int(start), int(end)) for start, end in old_ranges)
    new = sorted((int(start), int(end)) for start, end in new_ranges)
    links = _range_links(old, new)
    mapped: list[dict] = []
    for line in lines:
        row = _followed_line(line, old, new, links)
        if row is not None:
            mapped.append(row)
    gaps = uncovered_ranges(mapped, added_coverage(new, old)) if script is not None else []
    generated = subtitle_lines(script, gaps, fps) if gaps else []
    return merge_lines(mapped, generated)


def _range_links(old: list[tuple[int, int]],
                 new: list[tuple[int, int]]) -> dict[int, list[int]]:
    """旧区间 → 对应的新区间下标：先按重叠配（拆分/合并都在这），剩下的按平移配。"""
    links: dict[int, list[int]] = {}
    for old_index, old_range in enumerate(old):
        hits = [index for index, new_range in enumerate(new)
                if _range_overlaps(old_range, new_range)]
        if hits:
            links[old_index] = hits
    free = [index for index, new_range in enumerate(new)
            if not any(_range_overlaps(old_range, new_range) for old_range in old)]
    for old_index, old_range in enumerate(old):
        if old_index in links or not free:
            continue
        nearest = min(free, key=lambda index: abs(new[index][0] - old_range[0]))
        links[old_index] = [nearest]
        free.remove(nearest)
    return links


def _followed_line(line: dict, old: list[tuple[int, int]],
                   new: list[tuple[int, int]],
                   links: dict[int, list[int]]) -> dict | None:
    """一条行跟着它所在的旧区间走；那个区间被删了就返回 None。

    完全不跟任何旧区间重叠的行（用户手建在空镜外的字幕）**原样保留**：
    空镜怎么写回都不能删用户数据（审计 BUG-2）。注意渲染层目前还是整轨全烧，
    所以保留下来后导出会照烧（可能和原片自带字幕重影），"保留但不烧"是已知遗留。

    平移/夹紧前先看整行（平移后）是不是还被新区间的并集整段盖住 —— 是就原样返回：
    字幕跨在相邻两段的接缝上时两边画面都是空镜，没有理由把它裁到其中一边
    （用户报的"删空镜其他段字幕被改"就包括这种无谓夹短）。
    """
    start, end = int(line["start_frame"]), int(line["end_frame"])
    overlaps = [_cut_frames(start, end, span) for span in old]
    if not overlaps or max(overlaps) <= 0:
        return dict(line)
    # 只跟"被删掉的那段区间"重叠的行才删；跨在被删/保留接缝上的行按保留侧走。
    keepable = [index for index, cut in enumerate(overlaps) if cut > 0 and links.get(index)]
    if not keepable:
        return None
    home = max(keepable, key=lambda index: overlaps[index])
    target = max(links[home], key=lambda index: _cut_frames(start, end, new[index]))
    delta = _shift_of(old[home], new[target])
    shifted_start, shifted_end = start + delta, end + delta
    if covered_by_ranges(shifted_start, shifted_end, new):
        return {**line, "start_frame": shifted_start, "end_frame": shifted_end}
    clipped_start = max(shifted_start, new[target][0])
    clipped_end = min(shifted_end, new[target][1])
    if clipped_end <= clipped_start:      # 整行落在新区间外：这句不在替换段里了
        return None
    return {**line, "start_frame": clipped_start, "end_frame": clipped_end}


def _shift_of(old: tuple[int, int], new: tuple[int, int]) -> int:
    """整段搬家平移多少帧；拖边界/拆分/合并没有位移，返回 0。

    帧号是绝对的：只改区间一端时画面内容没动，行也不该动（靠夹紧解决超界）。
    只有时长一模一样才是在"整段搬家"，这时才按起点差平移字幕。
    """
    if new[1] - new[0] != old[1] - old[0]:
        return 0
    return new[0] - old[0]


def _cut_frames(start: int, end: int, span: tuple[int, int]) -> int:
    """[start, end) 和 span 重叠多少帧。"""
    return max(0, min(end, span[1]) - max(start, span[0]))


def _range_overlaps(left: tuple[int, int], right: tuple[int, int]) -> bool:
    """半开区间 [start, end) 有没有重叠：首尾相接不算。"""
    return left[0] < right[1] and right[0] < left[1]
