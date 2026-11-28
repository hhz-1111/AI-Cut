"""MIMO 排空镜提示词与决策解析：纯函数，不联网。"""

import json
from pathlib import Path

from server.domain.digital_human.placement import material_candidates
from server.domain.digital_human.plan_prompt import (
    PROMPT_VERSION,
    build_prompt,
    decisions_ok,
    parse_decisions,
)
from server.domain.video.project import ProjectCatalog

ROOT = Path(__file__).resolve().parent.parent

MATERIALS = [
    {"asset_id": "t1", "category": "示例老师乙老师单人体式", "duration_sec": 3.4,
     "summary": "示例老师乙老师一个人演示瑜伽体式", "tags": ["老师", "体式"]},
    {"asset_id": "p1", "category": "示例老师乙老师带学员练习", "duration_sec": 3.2,
     "summary": "示例老师乙老师手把手带学员", "tags": ["老师", "学员"]},
    {"asset_id": "neck", "category": "痛点/肩颈酸痛", "duration_sec": 2.0,
     "summary": "老师按压肩颈，学员僵硬酸痛", "tags": ["肩颈", "僵硬"]},
    {"asset_id": "run", "category": "户外运动", "duration_sec": 2.5,
     "summary": "户外跑步，跑得很累", "tags": ["跑步", "户外"]},
    {"asset_id": "grid", "category": "多宫格空镜", "duration_sec": 3.0,
     "summary": "多宫格展示多个体式", "tags": ["多宫格", "课程"]},
]

CLAUSES = [
    {"index": 0, "raw": "我再说一遍！", "text": "我再说一遍",
     "start_sec": 0.0, "end_sec": 1.36, "duration_sec": 1.36},
    {"index": 1, "raw": "五六十岁的女人，", "text": "五六十岁的女人",
     "start_sec": 1.36, "end_sec": 3.18, "duration_sec": 1.82},
    {"index": 2, "raw": "肩颈照样僵硬，", "text": "肩颈照样僵硬",
     "start_sec": 3.18, "end_sec": 4.77, "duration_sec": 1.59},
    {"index": 3, "raw": "别再靠跑2w步、", "text": "别再靠跑2w步",
     "start_sec": 4.77, "end_sec": 6.59, "duration_sec": 1.82},
    {"index": 4, "raw": "跳1小时广场舞来折磨自己了，", "text": "跳1小时广场舞来折磨自己了",
     "start_sec": 6.59, "end_sec": 9.77, "duration_sec": 3.18},
]


def _catalog():
    data = json.loads((ROOT / "config" / "projects.json").read_text(encoding="utf-8"))
    return ProjectCatalog.from_dict(data)


def _prompt(project_id, materials=None):
    catalog = _catalog()
    rows = materials if materials is not None else MATERIALS
    candidates = material_candidates(project_id, rows, catalog)
    return build_prompt(catalog, project_id, CLAUSES, candidates)


def test_提示词包含角色红绿黑和硬规则():
    prompt = _prompt("瑜伽")
    assert PROMPT_VERSION == "1"
    assert "剪辑师" in prompt
    assert "红（一律不配空镜" in prompt
    assert "绿（有画面意义才配）" in prompt
    assert "黑（不配）" in prompt
    assert "4.5 秒" in prompt
    assert "最多 4 条" in prompt
    assert "50%" in prompt


def test_提示词包含合法分类和画面说明():
    prompt = _prompt("瑜伽")
    assert "痛点/肩颈酸痛" in prompt
    assert "痛点/面色暗黄" in prompt
    assert "示例老师乙老师单人体式" in prompt
    assert "哪里痛" in prompt
    assert "多宫格空镜" not in prompt, "瑜伽配置里没有多宫格空镜，不该出现"


def test_提示词包含逐句语块和候选素材():
    prompt = _prompt("瑜伽")
    assert "[2] 3.18-4.77（1.59 秒）：肩颈照样僵硬" in prompt
    assert "#1 " in prompt
    assert "按压肩颈" in prompt
    assert "标签：肩颈、僵硬" in prompt


def test_提示词包含案例A和B的绿段对照():
    prompt = _prompt("瑜伽")
    assert "案例 A" in prompt
    assert "案例 B" in prompt
    assert "户外运动" in prompt
    assert "调养气色+疏通经络的瑜伽精品课" in prompt
    assert "各一半" in prompt


def test_提示词要求只回JSON并说明字段():
    prompt = _prompt("瑜伽")
    assert '"plan"' in prompt
    assert '"clause"' in prompt
    assert '"category"' in prompt
    assert '"split"' in prompt
    assert '"material"' in prompt
    assert "只回一个 JSON" in prompt


def test_普拉提提示词用本项目分类和多宫格():
    prompt = _prompt("普拉提")
    assert "示例老师甲老师单人体式" in prompt
    assert "多宫格空镜" in prompt
    assert "痛点/腰酸背痛" in prompt


def test_合法决策被正确解析():
    catalog = _catalog()
    candidates = material_candidates("瑜伽", MATERIALS, catalog)
    data = {"plan": [
        {"clause": 2, "broll": True, "category": "痛点/肩颈酸痛",
         "split": 1, "material": 2, "reason": "肩颈僵硬"},
        {"clause": 3, "broll": True, "category": "户外运动"},
    ]}
    decisions, warnings = parse_decisions(data, CLAUSES, "瑜伽", catalog, len(candidates))
    assert warnings == []
    assert set(decisions) == {2, 3}
    assert decisions[2]["category"] == "痛点/肩颈酸痛"
    assert decisions[2]["material"] == 2
    assert decisions[2]["reason"] == "肩颈僵硬"
    assert decisions[3]["split"] == 1
    assert decisions[3]["material"] is None


def test_非法决策被丢掉并给中文提示():
    catalog = _catalog()
    candidates = material_candidates("瑜伽", MATERIALS, catalog)
    data = {"plan": [
        {"clause": 2, "category": "痛点/肩颈酸痛", "material": 2},
        {"clause": 2, "category": "户外运动"},
        {"clause": 99, "category": "痛点"},
        {"clause": 1, "category": "多宫格空镜"},
        {"clause": 3, "category": "户外运动", "split": 3},
        {"clause": 4, "category": "户外运动", "material": 999},
        {"clause": 0, "broll": False, "category": "痛点"},
        "坏数据",
    ]}
    decisions, warnings = parse_decisions(data, CLAUSES, "瑜伽", catalog, len(candidates))
    assert set(decisions) == {2, 4}
    assert decisions[4]["material"] is None
    assert any("不存在的语块编号" in warning for warning in warnings)
    assert any("合法分类" in warning for warning in warnings)
    assert any("split" in warning for warning in warnings)
    assert any("素材编号" in warning for warning in warnings)
    assert any("两次" in warning for warning in warnings)


def test_模型没返回东西时解析为空():
    catalog = _catalog()
    assert parse_decisions(None, CLAUSES, "瑜伽", catalog, 5) == ({}, [])
    assert parse_decisions({}, CLAUSES, "瑜伽", catalog, 5) == ({}, [])
    assert parse_decisions({"plan": []}, CLAUSES, "瑜伽", catalog, 5) == ({}, [])


def test_decisions_ok检查plan结构():
    assert decisions_ok({"plan": [{"clause": 0}]}) is True
    assert decisions_ok({"plan": [{"clause": 0}, {"clause": 3, "category": "痛点"}]}) is True
    assert decisions_ok({}) is False
    assert decisions_ok({"plan": []}) is False
    assert decisions_ok({"plan": [{"clause": "0"}]}) is False
    assert decisions_ok({"plan": [{"n": 1}]}) is False
    assert decisions_ok({"plan": ["x"]}) is False
