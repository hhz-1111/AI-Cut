"""把分镜计划（+ 用户手动换的素材）变成可写进时间轴的 brolls。

这是「采纳」的唯一映射规则，后端 apply-plan 和测试共用：
  · 自动段：用计划里拆好的 pieces（带 src_in_frame，精确到帧）
  · 手动段：用户选的那一条整段放（src_in_frame=0，素材短时渲染器会循环）
  · 合并段：连续几段拼成一条更长的空镜（区间=组首 start → 组尾 end）；
    合并后超过单条上限（4.5 秒）就按组内段边界拆回多条，不造超长 broll

和 `api/routes_apply.py` 的分工：这里只做纯数据转换/校验；
素材文件是否存在、循环次数会不会超限，由接口拿着素材库去查。
"""

import math

from ..limits import BROLL_MAX_SEC
from ..timeline.fps_convert import scale_ranges


class PlanApplyError(ValueError):
    """计划/手动选择不合法。消息直接给人看。"""


def brolls_from_plan(plan: dict, overrides: dict[int, str] | None = None,
                     skips: list[int] | None = None,
                     merges: list[list[int]] | None = None,
                     warnings: list[str] | None = None,
                     max_broll_sec: float | None = None) -> list[dict]:
    """分镜计划 → 时间轴 brolls（按起点排序）。

    overrides：段下标 → 素材 asset_id。没给覆盖的段用自动方案。
    skips：段下标 → 这一段**整段跳过**（保留原空镜画面）。跳过段不生成任何 broll，
    所以补字幕时自然也不会覆盖它。越界段号直接报错，不能悄悄忽略 ——
    否则用户点的那段没生效，还会以为已经保留好了。
    merges：把连续几段合并成一条更长的空镜，如 [[2, 3, 4]]。组内段不再单独出 broll。
    warnings：给了就把"某段没配到素材、已保留原片"的中文提示追加进去（带段号/原因）。
    max_broll_sec：单条空镜最长秒数（配置 broll_max_sec）；没给就用 domain 默认 4.5。
    """
    segments = plan.get("segments") or []
    chosen = overrides or {}
    skipped = set(skips or ())
    groups = _validated_groups(segments, merges or [], skipped)
    max_frames = _max_frames(plan, max_broll_sec)

    _check_indexes(chosen, "手动换素材的段号", len(segments))
    _check_indexes(skipped, "保留原空镜的段号", len(segments))

    merged = {group[0]: _merged_brolls(plan, segments, number, group, chosen, max_frames)
              for number, group in enumerate(groups, start=1)}
    return _collect_rows(plan, segments, chosen, skipped, merged,
                         _all_indexes(groups), warnings)


def _max_frames(plan: dict, max_broll_sec: float | None) -> int:
    """单条空镜最长几帧：上限秒数 × 计划帧率，取整和 pieces 同口径（floor）。"""
    seconds = BROLL_MAX_SEC if max_broll_sec is None else float(max_broll_sec)
    try:
        fps = float(plan.get("fps") or 30)
    except (TypeError, ValueError):
        fps = 30.0
    return max(1, int(seconds * fps)) if fps > 0 else 1


def _collect_rows(plan: dict, segments: list[dict], chosen: dict[int, str],
                  skipped: set[int], merged: dict[int, list[dict]], inner: set[int],
                  warnings: list[str] | None) -> list[dict]:
    """逐段出 broll；没配到素材的段跳过并落到 warnings，不拖累其它段。"""
    rows: list[dict] = []
    for index, segment in enumerate(segments):
        if index in skipped:
            continue
        if index in merged:
            rows.extend(merged[index])
            continue
        if index in inner:
            continue
        if not (segment.get("pieces") or []) and index not in chosen:
            _add_missing_warning(warnings, index, segment)
            continue
        rows += _rows_of_segment(plan, segment, index, chosen)
    rows.sort(key=lambda row: row["start_frame"])
    return rows


def _add_missing_warning(warnings: list[str] | None, index: int,
                         segment: dict) -> None:
    if warnings is None:
        return
    note = str(segment.get("note") or "").strip()
    reason = note or "计划里这一段没有配素材"
    warnings.append(f"第 {index + 1} 段没配到素材，已保留原片画面（原因：{reason}）")


def _validated_groups(segments: list[dict], merges: list[list[int]],
                      skipped: set[int]) -> list[list[int]]:
    """合并组先过三道校验：形状/相邻关系、不能含跳过段、组内帧要首尾相接。"""
    groups = _merge_groups(segments, merges)
    _check_merge_skips(groups, skipped)
    _check_merge_gaps(segments, groups)
    return groups


def _merge_groups(segments: list[dict], merges: list[list[int]]) -> list[list[int]]:
    """校验合并组：至少两段、严格连续、不越界、不重叠。返回按组首排序的列表。"""
    groups: list[list[int]] = []
    seen: set[int] = set()
    for raw in merges:
        group = [int(index) for index in raw]
        if len(group) < 2:
            raise PlanApplyError(f"合并至少要两段：{group}")
        if any(group[i + 1] != group[i] + 1 for i in range(len(group) - 1)):
            raise PlanApplyError(f"只能合并连续的段：{group}")
        _check_indexes(group, "合并的段号", len(segments))
        _claim_indexes(group, seen)
        groups.append(group)
    groups.sort(key=lambda group: group[0])
    return groups


def _claim_indexes(group: list[int], seen: set[int]) -> None:
    """同一段只能进一个合并组。"""
    for index in group:
        if index in seen:
            raise PlanApplyError(f"第 {index + 1} 段被分到了两个合并组，一段只能进一个组")
        seen.add(index)


def _all_indexes(groups: list[list[int]]) -> set[int]:
    return {index for group in groups for index in group}


def _check_merge_skips(groups: list[list[int]], skipped: set[int]) -> None:
    for index in sorted(_all_indexes(groups) & skipped):
        raise PlanApplyError(
            f"第 {index + 1} 段是保留原空镜的，不能合并（先取消保留再合并）")


def _check_merge_gaps(segments: list[dict], groups: list[list[int]]) -> None:
    """组内相邻段必须首尾相接。中间有空隙就先拼不起来 —— 空镜会露馅。"""
    for group in groups:
        for left, right in zip(group, group[1:]):
            _check_neighbours(segments, left, right)


def _check_neighbours(segments: list[dict], left: int, right: int) -> None:
    left_end = int(segments[left].get("end_frame", 0))
    if left_end != int(segments[right].get("start_frame", 0)):
        raise PlanApplyError(
            f"第 {left + 1} 段和第 {right + 1} 段中间有空隙，不能合并")


def _merged_brolls(plan: dict, segments: list[dict], number: int,
                   group: list[int], chosen: dict[int, str],
                   max_frames: int) -> list[dict]:
    """合并组 → broll(s)：区间盖住组内所有段，素材按「最长段优先」选。

    超过单条上限就按组内段边界拆回多条 —— 合并是用户点的动作，但一条 8 秒的空镜
    观众会走神；自动路径本该守 4.5 秒，不能靠"用户点了合并"就造超长段。
    """
    start = int(segments[group[0]].get("start_frame", 0))
    end = int(segments[group[-1]].get("end_frame", 0))
    source_index, asset_id, src_in = _merged_source(segments, group, chosen)
    semantics = _semantics_of(plan, segments[source_index], group[0])
    semantics["merged_from"] = list(group)
    inner = [int(segments[index].get("start_frame", 0)) for index in group[1:]]
    bounds = _split_bounds(start, end, inner, max_frames)
    if len(bounds) == 1:
        return [_broll(f"br_plan_merged_{number}", start, end, asset_id, src_in, semantics)]
    return [_broll(f"br_plan_merged_{number}_{index + 1}", piece_start, piece_end,
                   asset_id, src_in, dict(semantics))
            for index, (piece_start, piece_end) in enumerate(bounds)]


def _split_bounds(start: int, end: int, cuts: list[int],
                  max_frames: int) -> list[tuple[int, int]]:
    """把 [start,end) 切成每段 ≤ max_frames：优先在组内段边界切，没有就按均分硬切。"""
    total = end - start
    count = max(1, math.ceil(total / max_frames)) if max_frames > 0 else 1
    if count == 1:
        return [(start, end)]
    usable = sorted({int(cut) for cut in cuts if start < int(cut) < end})
    bounds = [start]
    for index in range(1, count):
        remaining = count - index
        low = max(bounds[-1] + 1, end - remaining * max_frames)
        high = min(end, bounds[-1] + max_frames)
        ideal = start + total * index / count
        inside = [cut for cut in usable if low <= cut <= high]
        cut = min(inside, key=lambda item: (abs(item - ideal), item)) if inside \
            else min(max(round(ideal), low), high)
        bounds.append(cut)
    bounds.append(end)
    return list(zip(bounds, bounds[1:]))


def _merged_source(segments: list[dict], group: list[int],
                   chosen: dict[int, str]) -> tuple[int, str, int]:
    """用哪段的素材：最长段有 override 用它；否则组内最早的 override；否则组内第一条有 pieces 的段。

    最长段可能正好是"没配到素材"的那段（P3），这时退到组内其它有素材的段；
    整组都没素材且没 override 才报错（用户明确点了合并，得让人知道没东西可写）。
    """
    longest = max(group, key=lambda index: _duration_of(segments[index]))
    if longest in chosen:
        return longest, chosen[longest], 0
    for index in group:
        if index in chosen:
            return index, chosen[index], 0
    for index in [longest] + [item for item in group if item != longest]:
        pieces = segments[index].get("pieces") or []
        if pieces:
            piece = pieces[0]
            return (index, str(piece.get("asset_id", "")),
                    int(piece.get("src_in_frame", 0)))
    raise PlanApplyError(f"第 {group[0] + 1} 段的合并组没有配素材，先重新拆分或手动选一条")


def _duration_of(segment: dict) -> int:
    return int(segment.get("end_frame", 0)) - int(segment.get("start_frame", 0))


def _rows_of_segment(plan: dict, segment: dict, index: int,
                     chosen: dict[int, str]) -> list[dict]:
    """一段计划的 brolls：手动换的整段放；自动的按 pieces（每条素材片一条 broll）。"""
    start = int(segment.get("start_frame", 0))
    end = int(segment.get("end_frame", 0))
    semantics = _semantics_of(plan, segment, index)
    if index in chosen:
        return [_broll(f"br_plan_{index + 1}", start, end, chosen[index], 0, semantics)]

    pieces = segment.get("pieces") or []
    if not pieces:
        raise PlanApplyError(f"第 {index + 1} 段没有配素材，先重新拆分或手动选一条")
    _check_pieces(segment, index, start, end)
    return [_broll(f"br_plan_{index + 1}_{piece_index + 1}",
                   int(piece.get("start_frame", start)),
                   int(piece.get("end_frame", end)),
                   str(piece.get("asset_id", "")),
                   int(piece.get("src_in_frame", 0)), semantics)
            for piece_index, piece in enumerate(pieces)]


def _check_pieces(segment: dict, index: int, start: int, end: int) -> None:
    """同一块里的多条素材片必须首尾相接、盖满这一段（半开区间，首尾相接不算重叠）。"""
    pieces = segment.get("pieces") or []
    if len(pieces) <= 1:
        return
    cursor = start
    for piece in pieces:
        piece_start = int(piece.get("start_frame", cursor))
        piece_end = int(piece.get("end_frame", cursor))
        if piece_start != cursor or piece_end <= piece_start:
            raise PlanApplyError(
                f"第 {index + 1} 段的素材片不是首尾相接的（{cursor} → {piece_start}），"
                f"写回会露出原片画面；重新分析或手动合并这一段")
        cursor = piece_end
    if cursor != end:
        raise PlanApplyError(
            f"第 {index + 1} 段的素材片没盖满到区间末尾（{cursor} ≠ {end}），"
            f"写回会露出原片画面；重新分析或手动合并这一段")


def _check_indexes(indexes, label: str, count: int) -> None:
    unknown = sorted(index for index in indexes if index < 0 or index >= count)
    if unknown:
        raise PlanApplyError(f"{label}越界了：{unknown}（一共 {count} 段）")


def _semantics_of(plan: dict, segment: dict, index: int) -> dict:
    """这条 broll 属于哪个项目/分类/第几段。

    前端详情页要按"段"归组展示（一段可能拆成好几个 pieces），所以每条都带同一个段号。
    """
    return {
        "project": str(plan.get("project", "")),
        "category": str(segment.get("category", "")),
        "category_short": str(segment.get("category_short", "")),
        "segment_index": index,
    }


def ranges_of(brolls: list[dict]) -> list[tuple[int, int]]:
    """brolls → 被替换的区间。给补字幕用。"""
    return [(int(row["start_frame"]), int(row["end_frame"])) for row in brolls]


def blocks_from_plan(plan: dict, from_fps, to_fps,
                     brolls: list[dict]) -> list[dict]:
    """本次计划的检测块（工程帧口径），写进 `timeline.meta["broll_blocks"]`。

    计划里的 `source_intervals` 是源帧，按写回时同一条换算换成工程帧；
    老计划没有这个字段时退回"连续 broll 合并出来的块"（尽力而为，不拦写回）。
    """
    rows = plan.get("source_intervals") or []
    if rows:
        ranges = scale_ranges([(int(row["start_frame"]), int(row["end_frame"]))
                               for row in rows], from_fps, to_fps)
        return [{"start_frame": start, "end_frame": end} for start, end in ranges]
    return _contiguous_blocks(brolls)


def _contiguous_blocks(brolls: list[dict]) -> list[dict]:
    blocks: list[dict] = []
    for row in brolls:
        start, end = int(row["start_frame"]), int(row["end_frame"])
        if blocks and blocks[-1]["end_frame"] == start:
            blocks[-1]["end_frame"] = end
            continue
        blocks.append({"start_frame": start, "end_frame": end})
    return blocks


def merged_spans(plan: dict,
                 merges: list[list[int]] | None = None) -> dict[int, tuple[int, int]]:
    """每个段号 → 它所在合并组的总区间（不在组里的段没有条目）。

    接口校验手动素材的循环次数要按合并后的总帧数算，不能按单段 ——
    否则两段各 30 帧合并成 60 帧，单段能铺满、合并后却不够。
    """
    segments = plan.get("segments") or []
    spans: dict[int, tuple[int, int]] = {}
    for group in _merge_groups(segments, merges or []):
        span = (int(segments[group[0]].get("start_frame", 0)),
                int(segments[group[-1]].get("end_frame", 0)))
        for index in group:
            spans[index] = span
    return spans


def _broll(broll_id: str, start: int, end: int, asset_id: str,
           src_in_frame: int, semantics: dict) -> dict:
    if not asset_id:
        raise PlanApplyError("有一段没挑素材：素材 id 是空的")
    if end <= start:
        raise PlanApplyError(f"空镜区间不对：{start} → {end}（结束必须大于开始）")
    return {
        "id": broll_id,
        "start_frame": start,
        "end_frame": end,
        "status": "suggested",
        "asset": {"asset_id": asset_id, "src_in_frame": src_in_frame},
        "fit": {"mode": "cover_crop"},
        "locked": False,
        "semantics": semantics,
    }
