"""空镜区间的覆盖检查：brolls 和"原片空镜块"对不对得上。

纯函数，不碰文件、不碰 ffmpeg。plan_from_timeline 把这里的问题写成 PlanWarning ——
只提醒、不阻断：老工程可能手动保留了原片画面（块里留空是合法的），
真正会出错的是"检测块少盖一截""盖到块外的口播""两条空镜压在一起"。

块的来源是时间轴 `meta["broll_blocks"]`（apply 写回时存的工程帧口径）；
老工程没有这个字段就只做结构检查（越界/重叠/起止反了）。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class CoverageIssue:
    """一条覆盖问题。code 稳定、message 直接给人看。"""

    code: str
    message: str


def parse_blocks(raw) -> list[tuple[int, int]]:
    """时间轴 meta 里的块写法 → [(start_frame, end_frame), ...]。

    apply 写回存的是 `[{"start_frame": s, "end_frame": e}]`；
    手写/测试里用 `[[s, e]]` 也能读。
    """
    blocks: list[tuple[int, int]] = []
    for item in raw or []:
        if isinstance(item, dict):
            start = int(item.get("start_frame", 0) or 0)
            end = int(item.get("end_frame", 0) or 0)
        else:
            start, end = int(item[0]), int(item[1])
        if end > start:
            blocks.append((start, end))
    return blocks


def check_brolls(brolls, duration_frames: int) -> list[CoverageIssue]:
    """空镜自己的结构问题：起止反了、起点负数、超出片长、互相重叠。

    半开区间 `[start, end)`：首尾相接不算重叠。
    """
    issues: list[CoverageIssue] = []
    spans = sorted((int(b.start_frame), int(b.end_frame), str(b.id)) for b in brolls)

    for start, end, broll_id in spans:
        label = f"空镜 {broll_id}（{start}~{end}）"
        if end <= start:
            issues.append(CoverageIssue(
                "BROLL_BAD_RANGE",
                f"{label}的起止不对，结束必须大于开始"))
        elif start < 0:
            issues.append(CoverageIssue(
                "BROLL_NEGATIVE_START", f"{label}的起点是负数"))
        elif duration_frames > 0 and end > duration_frames:
            issues.append(CoverageIssue(
                "BROLL_OUT_OF_VIDEO",
                f"{label}超出了片长（成片共 {duration_frames} 帧），出片会失败"))

    widest: tuple[int, int, str] | None = None
    for start, end, broll_id in spans:
        if widest is not None and start < widest[1]:
            issues.append(CoverageIssue(
                "BROLL_OVERLAP",
                f"空镜 {widest[2]} 和 {broll_id} 压在一起了，重叠 {widest[1] - start} 帧"))
        if widest is None or end > widest[1]:
            widest = (start, end, broll_id)
    return issues


def check_coverage(blocks, brolls) -> list[CoverageIssue]:
    """brolls 并集 vs 原片空镜块：少盖、多盖、一条空镜横跨两块。

    块之间本来就有口播（未替换），所以"块和块之间的空档"不算问题 ——
    只比块内部和块外面。
    """
    want = _union(blocks)
    got = _union([(b.start_frame, b.end_frame) for b in brolls])
    issues: list[CoverageIssue] = []

    for start, end in _subtract(want, got):
        issues.append(CoverageIssue(
            "BROLL_COVERAGE_HOLE",
            f"原片空镜块 {start}~{end} 有 {end - start} 帧没被任何空镜盖住，"
            f"这段会露出原片画面"))
    for start, end in _subtract(got, want):
        issues.append(CoverageIssue(
            "BROLL_COVERAGE_EXTRA",
            f"空镜盖到了原片空镜块外面（{start}~{end}，{end - start} 帧），"
            f"可能把口播盖掉"))
    issues.extend(_cross_block_issues(want, brolls))
    return issues


def _cross_block_issues(blocks: list[tuple[int, int]],
                        brolls) -> list[CoverageIssue]:
    issues: list[CoverageIssue] = []
    for broll in brolls:
        start, end = int(broll.start_frame), int(broll.end_frame)
        inside = [block for block in blocks
                  if block[0] < end and start < block[1]]
        if len(inside) > 1:
            issues.append(CoverageIssue(
                "BROLL_SPANS_BLOCKS",
                f"空镜 {broll.id}（{start}~{end}）横跨了 {len(inside)} 个原片空镜块，"
                f"块与块之间的口播会被盖掉"))
    return issues


def _union(ranges) -> list[tuple[int, int]]:
    """合并重叠/相接的区间；空区间丢掉。"""
    merged: list[tuple[int, int]] = []
    for start, end in sorted((int(start), int(end)) for start, end in ranges):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _subtract(ranges: list[tuple[int, int]],
              holes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """ranges 里挖掉 holes 之后剩下的段（都是半开区间）。"""
    result: list[tuple[int, int]] = []
    for start, end in ranges:
        cursor = start
        for hole_start, hole_end in holes:
            if hole_end <= cursor or hole_start >= end:
                continue
            if hole_start > cursor:
                result.append((cursor, min(hole_start, end)))
            cursor = max(cursor, hole_end)
            if cursor >= end:
                break
        if cursor < end:
            result.append((cursor, end))
    return result
