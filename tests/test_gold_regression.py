"""金标回归（离线、可复现、默认 skip，`RUN_GOLD=1` 才跑）。

金标对比目前还在 `.scratch/bench/`（不进 git）：`run_bench.py` 跑真模型（花钱，不进 CI），
`evaluate.py` 用 openpyxl 读金标 xlsx 打分。这里把离线部分产品化：

1. 金标加载：本仓库 .venv 没装 openpyxl，用标准库（zipfile + ElementTree）读
   `docs/plans/金标集模板-v2-2026-11-22.xlsx`，不新增依赖。
2. 打分口径：决策/大类命中统计按 evaluate.py 固化（G12 不计分、G05/G06/G02 宽容），
   只复制规则、不复制文件读取；evaluate.py 还在时用一比一对拍守住漂移。
   已存模型结果（`results/*/plan.json` + `evaluation.json`）的快照对拍这次没做，
   要做的话照 `test_reference_*` 的写法加一条即可（.scratch 不进 git，先在本地跑）。

用法：
    .venv\\Scripts\\python.exe -m pytest tests/test_gold_regression.py -q      # 默认全 skip
    $env:RUN_GOLD='1'; .venv\\Scripts\\python.exe -m pytest tests/test_gold_regression.py -q
    # 本机实测：11 passed in 0.10s（含 .scratch 对拍）

为什么不用 openpyxl：不在 pyproject 依赖里（AGENTS：加依赖要问）。xlsx 本身是 zip+xml，
金标只有一张二维表，标准库够；evaluate.py 的 openpyxl 用测试里的 shim 顶掉，跑它自己的函数。
"""

import importlib.util
import json
import os
import re
import sys
import types
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLD_XLSX = REPO_ROOT / "docs" / "plans" / "金标集模板-v2-2026-11-22.xlsx"
GOLD_SHEET = "金标集"
PROJECT_ID = "prj_989156fefb24"
BENCH = REPO_ROOT / ".scratch" / "bench"
EVALUATE_PY = BENCH / "evaluate.py"

RUN_GOLD = os.environ.get("RUN_GOLD") == "1"
pytestmark = pytest.mark.skipif(
    not RUN_GOLD, reason="金标回归默认跳过：设 RUN_GOLD=1 才跑（离线、不调模型）")

_XML_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

# ---------- 打分口径（来源：.scratch/bench/evaluate.py，2026-11-22 版） ----------

#: 期望大类（用户口径）→ 素材库实际分类的包含关键字
KEYWORDS = [
    ("老师带学员", ["老师带学员"]),
    ("老师单人体式", ["老师单人体式"]),
    ("多宫格", ["多宫格"]),
    ("对着手机", ["对着手机"]),
    ("素人", ["素人"]),
    ("跑步", ["户外"]),
    ("利益点", ["利益点"]),
    ("痛点", ["痛点"]),
]
#: 用户 2026-11-22 确认：G12 留空不是"不能换"，换不换都行，不计分。
SKIP_DECISION = {"G12"}
#: 用户 2026-11-22 确认：老师带学员最优，配成素人（双人/单人）也算对；
#: G02 配素人/跟着手机练习都算对。
ACCEPT_ALT = {"G05": ["老师带学员", "素人"], "G06": ["老师带学员", "素人"],
              "G02": ["素人", "对着手机"]}
#: 覆盖判定：重叠 ≥ max(0.3 秒, 金标区间 30%) 才算这一段被计划盖住。
MIN_COVER_SEC = 0.3
COVER_RATIO = 0.3


# ---------- 标准库读 xlsx ----------

def _col_index(ref: str) -> int:
    letters = re.match(r"([A-Z]+)", ref).group(1)
    value = 0
    for char in letters:
        value = value * 26 + (ord(char) - 64)
    return value - 1


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        raw = archive.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    root = ET.fromstring(raw)
    return [
        "".join(node.text or "" for node in item.iter(_XML_NS + "t"))
        for item in root.findall(_XML_NS + "si")
    ]


def _sheet_paths(archive: zipfile.ZipFile) -> dict[str, str]:
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target") for rel in rels}
    paths = {}
    for sheet in workbook.find(_XML_NS + "sheets"):
        rel_id = sheet.get(_REL_NS + "id")
        target = targets.get(rel_id, "").lstrip("/")
        if not target.startswith("xl/"):
            target = "xl/" + target
        paths[sheet.get("name")] = target
    return paths


def read_xlsx_rows(path: Path, sheet: str) -> list[list]:
    """把一张工作表读成二维列表（str/float/None）。金标只有一张表，标准库够用。"""
    with zipfile.ZipFile(path) as archive:
        strings = _shared_strings(archive)
        target = _sheet_paths(archive)[sheet]
        root = ET.fromstring(archive.read(target))
        rows: list[list] = []
        for row in root.find(_XML_NS + "sheetData"):
            cells: dict[int, object] = {}
            for cell in row.findall(_XML_NS + "c"):
                index = _col_index(cell.get("r", "A1"))
                kind = cell.get("t")
                value_node = cell.find(_XML_NS + "v")
                if kind == "s" and value_node is not None:
                    value: object = strings[int(value_node.text)]
                elif kind == "inlineStr":
                    value = "".join(node.text or "" for node in cell.iter(_XML_NS + "t"))
                elif value_node is not None:
                    text = value_node.text or ""
                    try:
                        value = float(text)
                    except ValueError:
                        value = text
                else:
                    value = None
                cells[index] = value
            rows.append([cells.get(i) for i in range(max(cells) + 1)] if cells else [])
        return rows


# ---------- 金标加载 ----------

def load_gold(path: Path = GOLD_XLSX) -> list[dict]:
    """这一条工程的 12 行金标；列口径与 evaluate.py 一致。"""
    rows = read_xlsx_rows(path, GOLD_SHEET)
    gold = []
    for row in rows[1:]:
        if not row or not row[0]:
            continue
        if len(row) <= 12 or str(row[1] or "") != PROJECT_ID:
            continue
        gold.append({
            "no": str(row[0]),
            "start": float(row[3] or 0),
            "end": float(row[4] or 0),
            "expect": str(row[10] or "").strip() or "不换",
            "main": str(row[11] or ""),
            "sub": str(row[12] or ""),
            "copy": str(row[7] or ""),
        })
    return gold


# ---------- 打分（口径与 evaluate.py 一致） ----------

def expected_parts(main: str) -> list[str]:
    return [part.strip() for part in str(main).replace("或者", "或").split("或")
            if part.strip()]


def group_match(group: str, part: str) -> bool:
    if not group:
        return False
    for name, keywords in KEYWORDS:
        if name in part:
            return any(keyword in group for keyword in keywords)
    return part in group


def best_overlap(segments: list[dict], start: float, end: float) -> tuple[dict | None, float]:
    best, best_overlap_sec = None, 0.0
    for segment in segments:
        left = max(start, float(segment.get("start_sec") or 0))
        right = min(end, float(segment.get("end_sec") or 0))
        overlap = max(0.0, right - left)
        if overlap > best_overlap_sec:
            best, best_overlap_sec = segment, overlap
    return best, best_overlap_sec


def score(segments: list[dict], gold: list[dict] | None = None) -> dict:
    """决策命中/大类命中统计；口径同 evaluate.py（G12 不计分、G05/G06/G02 宽容）。"""
    gold = load_gold() if gold is None else gold
    decision_hit = decision_total = category_hit = category_total = 0
    missed, wrong_category, decision_wrong = [], [], []
    for row in gold:
        if row["no"] in SKIP_DECISION:
            continue
        decision_total += 1
        segment, overlap = best_overlap(segments, row["start"], row["end"])
        covered = bool(segment) and overlap >= max(
            MIN_COVER_SEC, (row["end"] - row["start"]) * COVER_RATIO)
        if row["expect"] == "不换":
            if covered:
                decision_wrong.append((row["no"], "期望不换但被换"))
            else:
                decision_hit += 1
            continue
        category_total += 1
        if not covered:
            missed.append(row["no"])
            continue
        decision_hit += 1
        group = str(segment.get("category") or "")
        hit = any(group_match(group, part) for part in expected_parts(row["main"]))
        alternatives = ACCEPT_ALT.get(row["no"])
        if not hit and alternatives:
            hit = any(keyword in group for keyword in alternatives)
        if hit:
            category_hit += 1
        else:
            wrong_category.append((row["no"], row["main"], group))
    return {
        "decision": f"{decision_hit}/{decision_total}",
        "category": f"{category_hit}/{category_total}",
        "missed": missed,
        "wrong_category": wrong_category,
        "decision_wrong": decision_wrong,
    }


# ---------- 造计划 ----------

def _segment_of(row: dict, category: str) -> dict:
    return {"start_sec": row["start"], "end_sec": row["end"], "category": category}


def matched_plan(gold: list[dict], overrides: dict[str, str] | None = None) -> list[dict]:
    """按金标「换」的行造一份理想计划；overrides 用来把某几行的 category 换掉。"""
    overrides = overrides or {}
    return [_segment_of(row, overrides.get(row["no"], row["main"]))
            for row in gold if row["expect"] != "不换" and row["no"] not in SKIP_DECISION]


# ---------- 对拍：.scratch/bench/evaluate.py（可选，存在才跑） ----------

class _Sheet:
    """evaluate.py 只用到 `wb[sheet].iter_rows(min_row=2, values_only=True)`。"""

    def __init__(self, rows: list[list]):
        self._rows = rows

    def iter_rows(self, min_row: int = 1, values_only: bool = False):
        for row in self._rows[min_row - 1:]:
            yield tuple(row)


def load_bench_evaluate():
    """按 .scratch/bench/evaluate.py 的原函数加载（openpyxl 用 shim 顶掉）。"""
    if not EVALUATE_PY.is_file():
        pytest.skip("没有 .scratch/bench/evaluate.py（scratch 目录不进 git）")
    fake_openpyxl = types.ModuleType("openpyxl")
    fake_openpyxl.load_workbook = lambda path, *a, **k: {
        GOLD_SHEET: _Sheet(read_xlsx_rows(Path(path), GOLD_SHEET))}
    previous = sys.modules.get("openpyxl")
    sys.modules["openpyxl"] = fake_openpyxl
    spec = importlib.util.spec_from_file_location("bench_evaluate", EVALUATE_PY)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            sys.modules.pop("openpyxl", None)
        else:
            sys.modules["openpyxl"] = previous
    if Path(getattr(module, "ROOT", "")).resolve() != REPO_ROOT:
        pytest.skip(f"evaluate.py 硬编码了别的仓库路径：{module.ROOT}")
    return module


# ---------- 测试：金标加载 ----------

def test_gold_workbook_has_expected_rows():
    rows = read_xlsx_rows(GOLD_XLSX, GOLD_SHEET)
    assert len(rows) == 31, "29 行金标 + 1 行备注 + 1 行表头"
    numbered = [row for row in rows[1:] if re.fullmatch(r"G\d\d", str(row[0] or ""))]
    assert [str(row[0]) for row in numbered] == [f"G{i:02d}" for i in range(1, 30)]
    assert len(rows[1:]) == 30, "除了 29 行金标还有 1 行备注（没有项目 id）"
    known_projects = {"prj_989156fefb24", "prj_f2d749331bfc", "prj_b6073c6d7841"}
    for row in numbered:
        assert len(row) >= 13
        assert str(row[1] or "") in known_projects, f"{row[0]} 项目 id 不在已知工程里"
        assert row[3] is not None and row[4] is not None, f"{row[0]} 缺起止秒"
        assert float(row[4]) > float(row[3]), f"{row[0]} 结束秒必须大于开始秒"


def test_gold_loads_this_project_rows():
    gold = load_gold()
    assert [row["no"] for row in gold] == [f"G{i:02d}" for i in range(1, 13)]
    assert len({row["no"] for row in gold}) == 12
    by_no = {row["no"]: row for row in gold}
    assert by_no["G12"]["expect"] == "不换", "G12 留空 = 不换（但整行不计分）"
    assert by_no["G11"]["expect"] == "不换"
    assert by_no["G01"]["expect"] == "换" and by_no["G01"]["main"] == "对着手机练习"
    assert sum(1 for row in gold if row["expect"] == "换") == 9


# ---------- 测试：决策 / 大类统计 ----------

def test_decision_denominator_excludes_g12():
    assert set(SKIP_DECISION) == {"G12"}
    report = score([])
    assert report["decision"] == "2/11", "12 行 - G12 = 11；不换的 G04/G11 天然命中"
    assert report["category"] == "0/9"
    assert report["missed"] == ["G01", "G02", "G03", "G05", "G06", "G07", "G08",
                                "G09", "G10"]


def test_matched_plan_scores_clean():
    report = score(matched_plan(load_gold()))
    assert report["decision"] == "11/11"
    assert report["category"] == "9/9"
    assert not report["missed"] and not report["wrong_category"]
    assert not report["decision_wrong"]


def test_covering_unexpected_range_is_decision_wrong():
    gold = load_gold()
    segments = matched_plan(gold)
    segments.append({"start_sec": 13.2, "end_sec": 15.77, "category": ""})  # G04 期望不换
    report = score(segments, gold)
    assert ("G04", "期望不换但被换") in report["decision_wrong"]
    assert "G04" not in report["missed"]


def test_overlap_threshold_uses_30_percent_or_half_second():
    gold = load_gold()
    g01 = next(row for row in gold if row["no"] == "G01")  # 0–3.4s
    tiny = [{"start_sec": 0.0, "end_sec": 0.8, "category": g01["main"]}]
    report = score(tiny, gold)
    assert "G01" in report["missed"], "只盖 0.8s（<30%）不算覆盖"
    enough = [{"start_sec": 0.0, "end_sec": 1.2, "category": g01["main"]}]
    assert "G01" not in score(enough, gold)["missed"], "盖 1.2s（≥30%）算覆盖"


# ---------- 测试：宽容口径 ----------

def test_accept_alt_leniency_for_g05_g06_g02():
    gold = load_gold()
    plan = matched_plan(gold, overrides={"G05": "素人体式/双人练习",
                                         "G06": "素人体式/单人练习",
                                         "G02": "素人体式"})
    report = score(plan, gold)
    for no in ("G05", "G06", "G02"):
        assert no not in [item[0] for item in report["wrong_category"]], f"{no} 应被宽容"
    assert report["decision"] == "11/11"
    assert report["category"] == "9/9"
    nos = {row["no"] for row in gold}
    assert set(ACCEPT_ALT) <= nos and set(SKIP_DECISION) <= nos, "口径表里出现金标没有的行"
    assert "G12" not in ACCEPT_ALT


def test_accept_alt_does_not_leak_to_other_rows():
    gold = load_gold()
    report = score(matched_plan(gold, overrides={"G01": "素人体式/双人练习"}), gold)
    assert ("G01", "对着手机练习", "素人体式/双人练习") in report["wrong_category"]
    assert report["category"] == "8/9", "G01 不在宽容名单里"
    # 大类错只扣大类，不扣决策
    wrong_only = score(matched_plan(gold, overrides={"G03": "素人体式"}), gold)
    assert wrong_only["decision"] == "11/11"
    assert ("G03", "利益点", "素人体式") in wrong_only["wrong_category"]


# ---------- 测试：G12 不计分 ----------

def test_g12_covering_does_not_change_score():
    gold = load_gold()
    base = score(matched_plan(gold), gold)
    with_g12 = matched_plan(gold) + [
        {"start_sec": 33.47, "end_sec": 35.37, "category": "利益点"}]  # G12 留空
    assert score(with_g12, gold) == base, "G12 被盖住既不加分也不扣分"
    assert score(with_g12, gold)["decision"] == "11/11"
    assert score(with_g12, gold)["decision_wrong"] == []


# ---------- 对拍：与 evaluate.py 同口径 ----------

def test_reference_loader_matches_bench_evaluate():
    bench = load_bench_evaluate()
    assert bench.load_gold() == load_gold(), "金标读取口径和 evaluate.py 不一致"


def test_reference_scorer_matches_bench_evaluate():
    bench = load_bench_evaluate()
    gold = load_gold()
    cases = [
        [],
        matched_plan(gold),
        matched_plan(gold, overrides={"G05": "素人体式", "G02": "素人体式"}),
        matched_plan(gold, overrides={"G01": "素人体式", "G03": "痛点"}),
    ]
    for case_no, segments in enumerate(cases):
        ours = score(segments, gold)
        theirs = bench.evaluate(f"case{case_no}", segments)
        for key in ("decision", "category", "missed", "wrong_category", "decision_wrong"):
            assert ours[key] == theirs[key], f"case{case_no} 的 {key} 与 evaluate.py 不一致"

