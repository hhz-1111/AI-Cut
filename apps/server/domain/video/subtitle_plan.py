"""给"被空镜替换掉的那几段"生成新字幕行。

空镜是整段盖住旧画面：原片烧在画面里的字幕会**物理消失**，所以替换段必须补上新字幕；
没被替换的地方原片字幕还在，**不能再烧一遍**，否则就是重影。

**以"块"为单位生成**：时间轴里同一块空镜可能被拆成好几条首尾相接的 broll（素材片），
字幕不能按素材片分界切断 —— 先按"首尾相接"合并回整块，再整块生成。

块边界处的三条规则（用户 2026-11-14 拍板）：
  · 外边界一帧不动；
  · 开头被切的那句**完整烧**（从块起点开始，文字不变），除非它同时跨过块尾；
  · 结尾被切的那句**整句不烧**（原片画面上还有整句，烧了就是重复）；
  · 块里最后一条完整句的结束拉到块尾（**只改时间，文字不动**）；
  · 块内连续烧，不因素材片分界切断。

**不再做"16 格断句重排"**：上屏行保持原片 1:1（同文合并除外），
超宽靠缩小字号解决（`domain.subtitle.fit_width`）。手动"断句重排"仍走
`subtitle_reflow`，那是用户显式点的动作。

起止直接用字幕自己的真实切换帧（`caption_track` 本地逐帧比出来的），
不用"每 1.5 秒采样"的帧号 —— 那样最多晚 1.77 秒，完全跟不上音频。

脚本（render_matched.py）和两个采纳接口（apply-plan / broll-intervals）共用这一份，
别各写一遍：`subtitle_work` 决定"哪些行保留、哪些区间重建"，接口拿着脚本去生成。
"""

from dataclasses import dataclass, field

from ..subtitle.provenance import ORIGIN_GENERATED, stamp
from .range_coverage import added_coverage, covered_by_ranges
from .script import VideoScript

#: 相邻两条字幕之间小于这么多帧的空档，当成"检测丢掉的短段"补上。
#: 再大就是真没字幕（没被替换的地方），补上去会跟原片字幕重影。
MAX_HOLE_FRAMES = 15

MODE_REGENERATE = "regenerate"
MODE_KEEP = "keep"
MODE_REGENERATE_CHANGED = "regenerate_changed"
#: 保留用户改过的文字，只把字幕夹进新的替换区间；空出来的地方再按文案补。
#: 手动编辑器拖空镜边界用这个 —— 既不会把改过的字冲掉，也不会让字幕悬空。
MODE_RETIME = "retime"
#: 字幕跟着空镜走：整段平移就平移，拉长补行、缩短夹紧、区间没了行也删。
#: 用户 2026-11-22 拍板的新模式；拆分/合并/换素材只传 keep，不进这里。
MODE_FOLLOW = "follow"
#: 拆段/合段/换素材：覆盖范围没变，字幕数据一个字都不碰，原样返回（用户 2026-11-22 要求）。
MODE_FIXED = "fixed"
#: 只做「平移/夹紧/删被删段的行」，绝不按源片文案生成新行。
#: 编辑器拖/移/删/保留统一用它：区间操作不该偷偷改字幕内容（P0，2026-11-28）。
MODE_CLAMP = "clamp"

#: 补字幕时，比这还短的缝不值得单独生成一条（一闪而过）
MIN_RETIME_GAP_FRAMES = 12
#: 裁到空镜边界后，跨边界的同文 caption 会被切成两行；间隔不超过这么多帧就连回去
MERGE_CLIPPED_GAP_FRAMES = 2
#: 夹到区间边界后可见部分短于这么多帧的字幕行直接丢掉：那是跨边界的半句残影，
#: 烧上去就是"下一句的碎块"（用户 2026-11-08 报的"几个小时的广场舞后面还有下句"）。
#: 整句仍会在原片画面上显示，丢掉这部分不会丢字。10 帧 @25fps = 0.4 秒。
MIN_CLAMPED_FRAMES = 10


@dataclass(frozen=True)
class SubtitleWork:
    """字幕任务单：哪些现有行原样保留、哪些区间要从文案重新生成。

    分开表示是故意的：生成文案要先找到源片脚本（慢、可能没有），
    接口能先看 `regenerate` 是否为空，为空就根本不用去读脚本。
    """

    keep: list[dict] = field(default_factory=list)
    regenerate: list[tuple[int, int]] = field(default_factory=list)


def subtitle_work(mode: str, lines: list[dict], new_ranges: list[tuple[int, int]],
                  old_ranges: list[tuple[int, int]] | None = None) -> SubtitleWork:
    """按模式决定字幕怎么来。纯函数。

    regenerate：全部替换段重建（旧行为）。
    keep：现有行夹进新区间后保留，只给被夹空/没行的区间补生成。
    regenerate_changed：只有边界跟旧区间不一样的那几段重建，没变的段一个字不动。
    时间轴里一条字幕都没有时，任何模式都等于"全部重建"。

    补生成区间按夹紧后的行算：跨两段的一条行夹进第一段后，第二段会空一段 ——
    那段画面已经被空镜盖住、原片字幕不存在，不补就是一片空白。
    """
    ranges = [(int(start), int(end)) for start, end in new_ranges]
    if mode == MODE_REGENERATE or not lines:
        return SubtitleWork(keep=[], regenerate=ranges)
    if mode == MODE_KEEP:
        keep = keep_lines_in_ranges(lines, ranges, old_ranges)
        return SubtitleWork(keep=keep, regenerate=ranges_without_lines(keep, ranges))

    changed = changed_ranges(old_ranges or [], ranges)
    keep = keep_lines_in_ranges(lines_not_in(lines, changed), ranges, old_ranges)
    stable = [item for item in ranges if item not in changed]
    return SubtitleWork(keep=keep,
                        regenerate=changed + ranges_without_lines(keep, stable))


def changed_ranges(old_ranges: list[tuple[int, int]],
                   new_ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """新区间里跟旧区间不完全相同的那些 —— 这些区间的字幕要重建。"""
    old = {(int(start), int(end)) for start, end in old_ranges}
    return [(int(start), int(end)) for start, end in new_ranges
            if (int(start), int(end)) not in old]


def lines_not_in(lines: list[dict], ranges: list[tuple[int, int]]) -> list[dict]:
    """去掉落在这些区间里的现有行（这些区间的字幕会重新生成，留着就重影了）。"""
    return [line for line in lines
            if not any(_overlaps(line, start, end) for start, end in ranges)]


def subtitle_lines(script: VideoScript, ranges: list[tuple[int, int]],
                   fps=30, origin: str = ORIGIN_GENERATED,
                   source: dict | None = None) -> list[dict]:
    """给这些被空镜盖住的区间生成字幕行（时间轴 `subtitles.lines` 的格式）。

    ranges 是成片里**被空镜盖住**的区间（半开区间）；首尾相接的先合并成块，
    字幕按整块生成，不因为素材片分界被切断。块边界规则见模块头。
    生成行统一标 `origin="generated"`；`source` 记"哪条源片/哪版文案生成的"（可选）。
    """
    lines: list[dict] = []
    for start, end in merge_blocks(ranges):
        rows = _block_rows(script, start, end)
        rows = merge_same_text(rows)
        if not rows:
            continue
        _bridge_small_holes(rows)
        rows[-1]["end_frame"] = end   # 最后一条完整句拉满到块尾，文字不动
        lines += rows

    lines.sort(key=lambda row: row["start_frame"])
    for index, row in enumerate(lines, start=1):
        row["id"] = f"se_{index}"
    return stamp(lines, origin, source)


def merge_blocks(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """把首尾相接的 broll 区间合并成一块。中间有空档的（真露原片）不合并。"""
    blocks: list[tuple[int, int]] = []
    for start, end in sorted((int(start), int(end)) for start, end in ranges):
        if end <= start:
            continue
        if blocks and blocks[-1][1] == start:
            blocks[-1] = (blocks[-1][0], end)
            continue
        blocks.append((start, end))
    return blocks


#: 块尾只超出这么多帧的句子仍然烧（夹到块尾，文字不动）。
#: 超出太多说明这句主要在没替换的原片画面上，烧了会和原片字幕重复。
MAX_TAIL_OVERFLOW_FRAMES = 10


def _block_rows(script: VideoScript, start: int, end: int) -> list[dict]:
    """一块空镜里该烧哪些上屏行（块边界规则在这一层落地）。

    · 结尾只超出一点点的句子保留（夹到块尾，文字不动）——用户实测：一场 3 秒空镜
      把“笑容自信美好”这种句尾甩掉，字幕就缺一句；
    · 结尾超出很多的整句不烧：它后面原片还会完整显示一次，烧了就是重复；
    · 开头被切的完整烧；块内完整保留，一条上屏一行，不改字。
    """
    rows: list[dict] = []
    for caption in script.captions_between(start, end):
        if not caption.text:
            continue
        if caption.end_frame > end:
            overflow = caption.end_frame - end
            if overflow > MAX_TAIL_OVERFLOW_FRAMES:
                continue
            rows.append({"start_frame": max(caption.start_frame, start),
                         "end_frame": end, "text": caption.text})
            continue
        rows.append({"start_frame": max(caption.start_frame, start),
                     "end_frame": caption.end_frame,
                     "text": caption.text})
    return rows


def merge_same_text(rows: list[dict]) -> list[dict]:
    """相邻同文合并成一条。

    原片字幕有淡入淡出：同一个画面上的字会被检测成两三条首尾相接的 caption，
    不合并就会在时间轴上出现 `体态更加挺拔` 连烧三遍、`从事普拉提教学` 烧两遍。
    中间空档大于 MAX_HOLE_FRAMES 的不合并 —— 那是真的隔了一会儿又说了一遍。
    """
    merged: list[dict] = []
    for row in rows:
        if merged and str(row["text"]) == str(merged[-1]["text"]):
            gap = int(row["start_frame"]) - int(merged[-1]["end_frame"])
            if gap <= MAX_HOLE_FRAMES:
                merged[-1]["end_frame"] = max(int(merged[-1]["end_frame"]),
                                             int(row["end_frame"]))
                continue
        merged.append(dict(row))
    return merged


def _bridge_small_holes(lines: list[dict]) -> None:
    """小空档接到下一条开始；大空档不动（那是没被替换的区域）。"""
    for index in range(len(lines) - 1):
        hole = lines[index + 1]["start_frame"] - lines[index]["end_frame"]
        if 0 < hole <= MAX_HOLE_FRAMES:
            lines[index]["end_frame"] = lines[index + 1]["start_frame"]


def keep_lines_in_ranges(lines: list[dict], ranges: list[tuple[int, int]],
                         old_ranges: list[tuple[int, int]] | None = None) -> list[dict]:
    """保留与这些区间有重叠的现有行，夹进重叠区间，并清掉夹紧后露出来的相邻同文。

    为什么要夹紧：只保留不夹紧的话，区间被改短后旧行还按原长度烧，超出部分落在
    没被替换的原片上，和原片自带的字幕叠成重影（用户报的"同一句出现两次"）。
    为什么要在这里去重：没有补生成行时（keep-only）不会走 merge_lines，旧工程的
    相邻同文就会原样烧进成片 —— 这是"沿用旧字幕行"最直接的重复源。
    old_ranges 给了（编辑器空镜写回）就保留"本来就不在任何旧区间里"的行，见 `_clamped_lines`。
    """
    clamped = _clamped_lines(lines, ranges, old_ranges)
    return _dedupe_adjacent_same(sorted(clamped, key=lambda row: int(row["start_frame"])))


def ranges_without_lines(lines: list[dict],
                         ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """这些区间里哪些一条现有字幕都没有盖着 —— 只有它们需要补生成。

    keep 模式下「先跳过、再恢复」的段：字幕当时被删掉了，恢复空镜时要补回来；
    已经有行盖着的区间不能重生成，否则会覆盖用户改过的文本。
    """
    return [(start, end) for start, end in ranges
            if not any(_overlaps(line, start, end) for line in lines)]


def merge_lines(kept: list[dict], generated: list[dict]) -> list[dict]:
    """保留行 + 补生成行合成一条按时间排好的字幕轨，相邻同文先合并。

    **id 沿用旧的不重排**：前端拿 id 记选中、动画面板也按 id 绑行，整轨重排会让
    用户选中的字幕"跳走"、外部引用也漂（审计 BUG-5）。只有新生成的行发新 id，
    跟旧 id 撞了才换号；id 仍然保证唯一（前端拿 id 当 key，重复会串行/串改）。
    两条来路（keep 的旧行、按文案补的行）可能各出一条同一句，不合并就在同一位置烧两遍。
    """
    rows = _rows_with_retained_ids(kept)
    taken = {str(row["id"]) for row in rows}
    for row in generated:
        line_id = _next_line_id(taken)
        taken.add(line_id)
        rows.append({**row, "id": line_id})
    return _dedupe_adjacent_same(sorted(rows, key=lambda row: row["start_frame"]))


def _rows_with_retained_ids(lines: list[dict]) -> list[dict]:
    """旧 id 原样保留；只有缺失或重复时才发新号（重复 id 会让前端串行）。"""
    taken: set[str] = set()
    rows: list[dict] = []
    for row in lines:
        line_id = str(row.get("id") or "")
        if not line_id or line_id in taken:
            line_id = _next_line_id(taken)
        taken.add(line_id)
        rows.append({**row, "id": line_id})
    return rows


def _next_line_id(taken: set[str]) -> str:
    index = len(taken) + 1
    while f"se_{index}" in taken:
        index += 1
    return f"se_{index}"


def _dedupe_adjacent_same(rows: list[dict]) -> list[dict]:
    """相邻同文合并成一条，保留更长覆盖。

    只有"相接/重叠或空档不超过 MERGE_CLIPPED_GAP_FRAMES 帧"才并：
    空档再大就是真的隔了几秒又说了一遍，合并等于丢词。
    """
    merged: list[dict] = []
    for row in rows:
        text = str(row.get("text") or "").strip()
        previous = merged[-1] if merged else None
        if previous is not None and text and text == str(previous.get("text") or "").strip():
            gap = int(row["start_frame"]) - int(previous["end_frame"])
            if gap <= MERGE_CLIPPED_GAP_FRAMES:
                previous["end_frame"] = max(int(previous["end_frame"]),
                                             int(row["end_frame"]))
                continue
        merged.append(dict(row))
    return merged


def _overlaps(line: dict, start: int, end: int) -> bool:
    """半开区间 [start, end)：首尾相接不算重叠。"""
    return int(line["start_frame"]) < end and start < int(line["end_frame"])


# ---------- 手动拖区间时的字幕保留（retime） ----------

def retime_lines(lines: list[dict], ranges: list[tuple[int, int]],
                 script: VideoScript | None = None, fps=30,
                 old_ranges: list[tuple[int, int]] | None = None) -> list[dict]:
    """保留已有字幕的文字，只把每条夹进新的替换区间；空出来的缝按文案补。

    为什么不能直接用 regenerate_changed：那会把改过的段整段从文案重建，
    用户手打的字就没了；只用 keep 又会让区间变短时字幕悬空、变长时没字幕。
    old_ranges 给了就只补「这次新盖住的画面」（见 `added_coverage`），旧区间里
    用户删出来的缝不补 —— 否则删掉的字幕会被按源片文案复活（审计 BUG-4）。
    """
    clamped = _clamped_lines(lines, ranges, old_ranges)
    if script is None:
        return merge_lines(clamped, [])

    targets = added_coverage(ranges, old_ranges) if old_ranges is not None else ranges
    gaps = uncovered_ranges(clamped, targets)
    generated = subtitle_lines(script, gaps, fps) if gaps else []
    return merge_lines(clamped, generated)


def _clamped_lines(lines: list[dict], ranges: list[tuple[int, int]],
                   old_ranges: list[tuple[int, int]] | None = None) -> list[dict]:
    """每条字幕夹进它重叠的那段区间（跨接缝按并集判断，整段被盖住就原样留）；
    完全落在替换区间外的行分三种情况。

    · 给了 old_ranges、且这行落在某个旧区间里 → 丢掉：那段区间这次被删/改短了，
      画面已经是原片，原片自己的字幕还在，再烧一遍就是重影（行为不变）；
    · 给了 old_ranges、但行本来就不在任何旧区间里 → 原样保留：用户手建在空镜外的
      字幕是用户数据，空镜写回不能偷偷删（审计 BUG-2）。注意渲染层目前还是整轨全烧，
      所以这行导出时会被烧进成片（可能和原片自带字幕重影，"保留但不烧"是已知遗留）；
    · 没给 old_ranges（apply-plan 全量重建这种"不知道改之前"的入口）→ 沿用旧行为丢弃。

    夹完短于 `MIN_CLAMPED_FRAMES` 的残句也丢掉：跨边界的半句只剩一两帧，
    烧上去就是一闪而过的小字块，下一段会从完整句子重新生成，不会丢字。
    """
    result: list[dict] = []
    for line in lines:
        clamped = _clamped_line(line, ranges)
        if clamped is not None:
            result.append(clamped)
        elif old_ranges is not None and not _in_any_range(line, old_ranges):
            result.append(dict(line))
    return result


def _clamped_line(line: dict, ranges: list[tuple[int, int]]) -> dict | None:
    """夹进「夹完最长」的那段区间；整段被空镜盖住就一帧不动；残句丢掉。

    相邻空镜首尾相接，一条字幕跨在接缝上时会同时命中两段。以前取"第一个命中的
    区间"：接缝前只压到 9 帧就当残句丢，后面那段 33 帧也不看 —— 删别的空镜时
    这条字幕就跟着没了（用户报的"删空镜其他段字幕一起删"）。现在：
      · 整段在区间并集里（包括跨接缝）→ 原样返回，时间/文字/id 都不动；
      · 只有一部分露在区间外 → 夹进重叠最长的那段；
      · 夹完还是残句（< MIN_CLAMPED_FRAMES）才丢。
    """
    start, end = int(line["start_frame"]), int(line["end_frame"])
    if covered_by_ranges(start, end, ranges):
        return dict(line)
    best: tuple[int, int] | None = None
    for range_start, range_end in ranges:
        if start < range_end and range_start < end:
            clipped_start = max(start, range_start)
            clipped_end = min(end, range_end)
            if best is None or clipped_end - clipped_start > best[1] - best[0]:
                best = (clipped_start, clipped_end)
    if best is None or best[1] - best[0] < MIN_CLAMPED_FRAMES:
        return None
    return {**line, "start_frame": best[0], "end_frame": best[1]}


def _in_any_range(line: dict, ranges: list[tuple[int, int]]) -> bool:
    return any(_overlaps(line, start, end) for start, end in ranges)


def uncovered_ranges(lines: list[dict], ranges: list[tuple[int, int]],
                     min_gap: int = MIN_RETIME_GAP_FRAMES) -> list[tuple[int, int]]:
    """这些替换区间里，哪些子段一条字幕都没盖着（拖长之后新出现的画面就在这）。"""
    ordered = sorted(lines, key=lambda row: int(row["start_frame"]))
    gaps: list[tuple[int, int]] = []
    for range_start, range_end in ranges:
        cursor = range_start
        for line in ordered:
            start, end = int(line["start_frame"]), int(line["end_frame"])
            if end <= range_start or start >= range_end:
                continue
            if start > cursor:
                gaps.append((cursor, min(start, range_end)))
            cursor = max(cursor, min(end, range_end))
        if cursor < range_end:
            gaps.append((cursor, range_end))
    return [(start, end) for start, end in gaps if end - start >= min_gap]

