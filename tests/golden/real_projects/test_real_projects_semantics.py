"""真实工程 fixture 的 P0 字幕回归：clamp / retime / fixed × 拖边界 / 拉长 / 删除 / 移动。

fixture 与脱敏规则见同目录 README.md；文字/asset 都是假的，结构（帧号、条数、接缝）来自真实工程。

锁定的行为：
  · clamp（P0 目标）：只夹紧/平移/删被删段的行，**不生成新行**；区间外行、跨接缝行不被删。
  · retime（兼容旧模式）：保留文字/id；区间外/跨接缝行不被误删；夹紧按旧规则。
  · fixed：整份字幕一条都不动。
  · 数字人工程：任何写回模式都整轨原样返回。
  · 无 broll 纯字幕工程：任何模式都整轨保留。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from server.api import apply_subtitles
from server.domain.timeline import Timeline
from server.domain.video import subtitle_plan
from server.domain.video.range_coverage import covered_by_ranges
from server.domain.video.subtitle_follow import follow_lines
from server.domain.video.subtitle_plan import retime_lines

FIXTURES = Path(__file__).parent
REAL_FIXTURES = ["rework_9x27", "rework_8x20"]

# 每个 fixture 做哪些操作（移动只在 rework_8x20 上造，因为它的空镜间隙够长）
OPS = [
    ("rework_9x27", "drag_boundary"),
    ("rework_9x27", "extend"),
    ("rework_9x27", "delete_middle"),
    ("rework_8x20", "drag_boundary"),
    ("rework_8x20", "extend"),
    ("rework_8x20", "delete_middle"),
    ("rework_8x20", "move"),
]

MODE_CLAMP = getattr(subtitle_plan, "MODE_CLAMP", "")


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.timeline.json").read_text(encoding="utf-8"))


def lines_of(data: dict) -> list[dict]:
    return [dict(line) for line in data["subtitles"]["lines"]]


def ranges_of(data: dict) -> list[tuple[int, int]]:
    return [(int(b["start_frame"]), int(b["end_frame"])) for b in data["brolls"]]


def by_id(rows: list[dict]) -> dict[str, dict]:
    return {str(row["id"]): row for row in rows}


def overlaps(line: dict, span: tuple[int, int]) -> bool:
    start, end = int(line["start_frame"]), int(line["end_frame"])
    return start < span[1] and span[0] < end


def outside_ids(data: dict) -> set[str]:
    """完全不在任何空镜区间里的行（用户手建在原片画面上的）。"""
    ranges = ranges_of(data)
    return {str(line["id"]) for line in lines_of(data)
            if not any(overlaps(line, span) for span in ranges)}


def cross_seam_ids(data: dict) -> set[str]:
    """跨在 broll 边界上、且整行被旧 broll 并集盖住的行（真正的"跨接缝"）。"""
    ranges = ranges_of(data)
    boundaries = {end for _, end in ranges[:-1]}
    result = set()
    for line in lines_of(data):
        start, end = int(line["start_frame"]), int(line["end_frame"])
        if not any(start < boundary < end for boundary in boundaries):
            continue
        if covered_by_ranges(start, end, ranges):
            result.add(str(line["id"]))
    return result


def operation(fixture: str, op: str) -> dict:
    """返回一次编辑操作：old_ranges / new_ranges / 被改的旧下标 / 被删的旧区间 / 移动信息。"""
    data = load(fixture)
    old = ranges_of(data)
    new = list(old)
    changed: list[int] = []
    removed: tuple[int, int] | None = None
    moved: tuple[tuple[int, int], tuple[int, int]] | None = None

    if op == "drag_boundary":
        # 第 1 段空镜尾往左拖 23 帧（缩边界）
        index = 0
        start, end = new[index]
        new[index] = (start, end - 23)
        changed = [index]
    elif op == "extend":
        # 拉长一段空镜（接在空镜间隙前的那段）
        index = 6 if fixture == "rework_9x27" else 5
        start, end = new[index]
        new[index] = (start, end + 42)
        changed = [index]
    elif op == "delete_middle":
        # 删除中间一段空镜（两 fixture 都选边界上没有"跨接缝行"的那段）
        index = 6 if fixture == "rework_9x27" else 3
        removed = old[index]
        new.pop(index)
        changed = [index]
    elif op == "move":
        # 整段搬家、时长不变：458–577 → 200–319（rework_8x20 的 189–458 间隙）
        index = 2
        start, end = old[index]
        new[index] = (200, 200 + (end - start))
        moved = (old[index], new[index])
        changed = [index]
    else:  # pragma: no cover
        raise AssertionError(op)

    return {"data": data, "old": old, "new": new, "changed": changed,
            "removed": removed, "moved": moved}


def deleted_only_ids(data: dict, removed: tuple[int, int]) -> set[str]:
    """只和"被删掉的那段"重叠、和保留下来的区间都不重叠的行（按规则应该被删）。"""
    kept = [span for span in ranges_of(data) if span != removed]
    return {str(line["id"]) for line in lines_of(data)
            if overlaps(line, removed) and not any(overlaps(line, span) for span in kept)}


def untouched_ids(data: dict, changed_ranges: list[tuple[int, int]]) -> set[str]:
    """不和任何"被改的旧区间"重叠、也不在区间外的行（这些行在任何模式下都不该动）。"""
    result = set()
    outside = outside_ids(data)
    for line in lines_of(data):
        line_id = str(line["id"])
        if line_id in outside:
            continue
        if any(overlaps(line, span) for span in changed_ranges):
            continue
        result.add(line_id)
    return result


def apply_pure(mode: str, data: dict, old: list[tuple[int, int]],
               new: list[tuple[int, int]]) -> list[dict]:
    """把 fixture 交给三种模式的纯函数（clamp 的接线另有用例守）。"""
    lines = lines_of(data)
    if mode == "clamp":
        return follow_lines(lines, old, new, script=None, fps=30)
    if mode == "retime":
        return retime_lines(lines, new, script=None, fps=30, old_ranges=old)
    if mode == "fixed":
        return [dict(line) for line in lines]
    raise AssertionError(mode)


def subtitles_for_lines(monkeypatch, data: dict, mode: str,
                        old: list[tuple[int, int]], new: list[tuple[int, int]]) -> list[dict]:
    """走真实入口 apply_subtitles.subtitles_for（不读文案：script_of_source 打桩成 None）。"""
    monkeypatch.setattr(apply_subtitles, "script_of_source", lambda *args, **kwargs: None)
    timeline = Timeline.from_dict(data)
    brolls = [{"id": f"br_{index + 1}", "start_frame": start, "end_frame": end,
               "asset": {"asset_id": "fixture_asset_01"}}
              for index, (start, end) in enumerate(new)]
    subtitles, _warning = apply_subtitles.subtitles_for(
        object(), timeline, brolls, mode, old_ranges=old)
    return [dict(line) for line in subtitles.get("lines") or []]


# ---------------------------------------------------------------- fixture 自检

def test_fixtures_are_clean_and_structural():
    for name in REAL_FIXTURES:
        data = load(name)
        assert data["project_id"].startswith("fixture_")
        assert len(data["brolls"]) in (8, 9)
        assert len(data["subtitles"]["lines"]) in (21, 28)
        # 文字全部脱敏；没有路径/素材名/字体
        text = json.dumps(data, ensure_ascii=False)
        assert "/" not in text and "\\" not in text
        assert not re.search(r"\.(mp4|mov|ttf|otf)", text)
        assert all(re.fullmatch(r"测试字幕\d+", line["text"])
                   for line in data["subtitles"]["lines"])
        assert not any(key in text for key in ("style_override", "char_times",
                                               "upload", "workspace"))
        # 结构：brolls 有序不重叠、帧号 int、start < end
        ranges = ranges_of(data)
        assert ranges == sorted(ranges)
        for (_, end), (start, _) in zip(ranges, ranges[1:]):
            assert end <= start
        for line in data["subtitles"]["lines"]:
            assert isinstance(line["start_frame"], int)
            assert line["start_frame"] < line["end_frame"]

    first = load("rework_9x27")
    second = load("rework_8x20")
    assert len(outside_ids(first)) == 1
    assert len(outside_ids(second)) == 1
    assert len(cross_seam_ids(first)) >= 5  # 原工程 7 条跨接缝
    assert cross_seam_ids(second) == set()  # 这个 fixture 原工程没有跨接缝行


# ---------------------------------------------------------------- clamp：P0 目标模式

@pytest.mark.parametrize("fixture,op", OPS)
def test_clamp_keeps_outside_and_cross_seam_rows_without_generating(fixture, op, monkeypatch):
    ctx = operation(fixture, op)
    data, old, new = ctx["data"], ctx["old"], ctx["new"]
    original = by_id(lines_of(data))
    changed_old = [old[index] for index in ctx["changed"]]
    outside = outside_ids(data)
    cross = cross_seam_ids(data)
    untouched = untouched_ids(data, changed_old)
    deleted = deleted_only_ids(data, ctx["removed"]) if ctx["removed"] else set()

    # clamp 已经接进真实入口时走 subtitles_for（P0-A 后）；没接时先按契约用 follow_lines(script=None)
    if MODE_CLAMP:
        result = subtitles_for_lines(monkeypatch, data, "clamp", old, new)
    else:
        result = apply_pure("clamp", data, old, new)
    got = by_id(result)

    # 不生成新行，也不多出重复 id
    assert set(got) <= set(original), "clamp 生成了新行：" + str(set(got) - set(original))
    assert len(result) == len(got)

    # 被删段里的行按规则删；其余行都还在
    assert set(got) == set(original) - deleted

    # 区间外行：不删、时间/文字/id 都不动（clamp 连夹紧都不该做）
    for line_id in outside:
        assert line_id in got
        assert got[line_id] == original[line_id]

    # 跨接缝行：不删、文字/id 不变；没有被这次操作改到的接缝行连时间都不动
    for line_id in cross:
        assert line_id in got, f"跨接缝行被删：{line_id}"
        assert got[line_id]["text"] == original[line_id]["text"]
    for line_id in cross & untouched:
        assert got[line_id] == original[line_id]

    # 没被操作碰到的行完全不动
    for line_id in untouched:
        assert got[line_id] == original[line_id]

    # 被删段的行不能出现
    for line_id in deleted:
        assert line_id not in got

    # 整段搬家（时长不变）：行跟着平移同样帧数，文字/id 不变
    if ctx["moved"]:
        (old_start, _old_end), (new_start, _new_end) = ctx["moved"]
        delta = new_start - old_start
        for line in lines_of(data):
            if not overlaps(line, ctx["moved"][0]):
                continue
            line_id = str(line["id"])
            assert line_id in got
            assert got[line_id]["start_frame"] == int(line["start_frame"]) + delta
            assert got[line_id]["end_frame"] == int(line["end_frame"]) + delta
            assert got[line_id]["text"] == line["text"]

    # 所有结果仍是合法半开区间
    for line in result:
        assert isinstance(line["start_frame"], int)
        assert isinstance(line["end_frame"], int)
        assert line["start_frame"] < line["end_frame"]


# ---------------------------------------------------------------- retime：兼容旧模式

@pytest.mark.parametrize("fixture,op", OPS)
def test_retime_keeps_outside_and_cross_seam_rows(fixture, op):
    ctx = operation(fixture, op)
    data, old, new = ctx["data"], ctx["old"], ctx["new"]
    original = by_id(lines_of(data))
    changed_old = [old[index] for index in ctx["changed"]]
    outside = outside_ids(data)
    cross = cross_seam_ids(data)
    untouched = untouched_ids(data, changed_old)
    deleted = deleted_only_ids(data, ctx["removed"]) if ctx["removed"] else set()

    result = apply_pure("retime", data, old, new)
    got = by_id(result)

    assert set(got) <= set(original), "retime 生成了新行：" + str(set(got) - set(original))
    assert len(result) == len(got)

    # 区间外行：不删、文字/id 不变。若它完全不和新区间相交，时间也不该动；
    # 若新拉长的区间盖到它，按 retime 旧规则只允许夹紧时间，不许删。
    for line_id in outside:
        assert line_id in got, f"区间外行被删：{line_id}"
        line = original[line_id]
        assert got[line_id]["text"] == line["text"]
        if not any(overlaps(line, span) for span in new):
            assert got[line_id] == line

    # 跨接缝行：不删、文字/id 不变；没被改到的接缝行时间也不动
    for line_id in cross:
        assert line_id in got, f"跨接缝行被删：{line_id}"
        assert got[line_id]["text"] == original[line_id]["text"]
    for line_id in cross & untouched:
        assert got[line_id] == original[line_id]

    # 没被操作碰到的行完全不动；被删段的行不能出现
    for line_id in untouched:
        assert got[line_id] == original[line_id]
    for line_id in deleted:
        assert line_id not in got

    for line in result:
        assert isinstance(line["start_frame"], int)
        assert isinstance(line["end_frame"], int)
        assert line["start_frame"] < line["end_frame"]


# ---------------------------------------------------------------- fixed：完全不动

@pytest.mark.parametrize("fixture,op", OPS)
def test_fixed_never_touches_subtitles(fixture, op):
    ctx = operation(fixture, op)
    result = apply_pure("fixed", ctx["data"], ctx["old"], ctx["new"])
    assert result == lines_of(ctx["data"])


# ---------------------------------------------------------------- 数字人 / 无 broll

def test_digital_human_returns_subtitles_unchanged(monkeypatch):
    data = load("digital_human")
    assert data["meta"]["digital_task_id"]
    expected = lines_of(data)
    # 拖边界 / 删除中间段都试一遍；数字人分支应原样返回（不夹、不删、不补）
    for new in (
        [(0, 120), (120, 260), (360, 480), (480, 600)],
        [(0, 120), (120, 260), (480, 600)],
    ):
        for mode in ("clamp", "retime", "fixed"):
            result = subtitles_for_lines(monkeypatch, data, mode, ranges_of(data), new)
            assert result == expected
            assert [row["id"] for row in result] == [row["id"] for row in expected]


def test_no_broll_keeps_all_subtitles(monkeypatch):
    data = load("no_broll_subtitles")
    expected = lines_of(data)
    old: list[tuple[int, int]] = []
    new: list[tuple[int, int]] = []
    # clamp 用纯函数（还没接 mode 前也先锁语义）；retime/fixed 走真实入口
    assert by_id(follow_lines(lines_of(data), old, new, script=None)) == by_id(expected)
    for mode in ("retime", "fixed"):
        result = subtitles_for_lines(monkeypatch, data, mode, old, new)
        assert by_id(result) == by_id(expected)
        assert len(result) == len(expected)


# ---------------------------------------------------------------- clamp 接线（P0-A 后自动启用）

@pytest.mark.skipif(not MODE_CLAMP, reason="P0-A 的 MODE_CLAMP 还没落地，接线用例暂跳过")
def test_clamp_is_wired_into_subtitles_for(monkeypatch):
    fixture, op = "rework_9x27", "drag_boundary"
    ctx = operation(fixture, op)
    data, old, new = ctx["data"], ctx["old"], ctx["new"]
    expected = follow_lines(lines_of(data), old, new, script=None)
    actual = subtitles_for_lines(monkeypatch, data, "clamp", old, new)

    expected_by_id, actual_by_id = by_id(expected), by_id(actual)
    assert set(actual_by_id) == set(expected_by_id)
    for line_id, row in expected_by_id.items():
        assert actual_by_id[line_id] == row
    assert not [row for row in actual
                if row["text"] not in {line["text"] for line in lines_of(data)}]
