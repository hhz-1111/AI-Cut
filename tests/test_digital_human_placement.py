"""P2 排空镜纯函数：用用户逐句案例 A/B 验证保护段、拆分、老师上限、素材选择。"""

import json
from pathlib import Path

from server.domain.digital_human.placement import (
    MAX_BROLL_SEC,
    MAX_TEACHER_CLIPS,
    material_candidates,
    plan_placement,
    role_of,
)
from server.domain.video.project import ProjectCatalog

ROOT = Path(__file__).resolve().parent.parent

CASE_A = (
    ("我再说一遍！", 1.36), ("五六十岁的女人，", 1.82),
    ("别再靠跑2w步、", 1.82), ("跳1小时广场舞来折磨自己了，", 3.18),
    ("再这么练下去，", 1.59), ("就算坚持再久，", 1.59),
    ("肩颈照样僵硬，", 1.59), ("气色依旧蜡黄，", 1.59),
    ("完全是白费功夫。", 1.82), ("想要真正地调理身体、", 2.27),
    ("浑身通透，", 1.14), ("就别搞这些花里胡哨的，", 2.50),
    ("听我的，", 0.91), ("练习五行经络瑜伽就够了！", 2.73),
    ("我呢就把这一套有助于调养气色、", 3.41), ("疏通经络淤堵的瑜伽精品课，", 2.95),
    ("就放到下方的链接里了，", 2.50), ("你花2秒钟时间就能领取到手机上。", 3.64),
    ("每天20分钟，", 1.59), ("在家跟着练，", 1.36),
    ("动作简单、", 1.14), ("容易坚持、", 1.14),
    ("效果也能看得见。", 1.82), ("我呢会手把手地教学，", 2.27),
    ("每个体式拆分讲解，", 2.05), ("无论年纪多大有没有基础都能学得会！", 3.86),
    ("别再犹豫了，", 1.36), ("赶紧点击下方链接练起来吧！", 2.95),
)

CASE_B = (
    ("如果你不学，", 1.36), ("你就永远不知道，", 1.82),
    ("练完普拉提的身材会有多好，", 2.95), ("腰腹紧致有线条、", 1.82),
    ("体态挺拔有气质，", 1.82), ("还能放松咱们久坐久站的酸痛肌肉。", 3.64),
    ("现在为了45岁以上的朋友们，", 3.18), ("不靠挨饿，", 1.14),
    ("更不靠伤关节的运动去瘦身，", 2.95), ("我宣布，", 0.91),
    ("把我的5天美体普拉提课程，", 2.95), ("公开放送给大家，", 1.82),
    ("不用您下载，", 1.36), ("也不需要有基础，", 1.82),
    ("只需要你点击下方链接，", 2.50), ("我就把学习的资格，", 2.05),
    ("直接发到您的手机上。", 2.27), ("哈喽大家好，", 1.36),
    ("我是国家一级运动员示例老师甲，", 2.73), ("我会把17年的塑形美体经验，", 3.18),
    ("在线上课堂中，", 1.59), ("毫无保留的教授给你。", 2.27),
    ("要是有听不懂、", 1.59), ("没学会的，", 1.14),
    ("都能随时回放课程练习，", 2.50), ("或者咨询我们的助教老师。", 2.73),
    ("学习名额可能放送的差不多啦，", 3.18), ("快点击链接，", 1.36),
    ("跟我开启美丽自信的普拉提之旅吧。", 3.64),
)

YOGA_MATERIALS = [
    {"asset_id": "t1", "category": "示例老师乙老师单人体式", "duration_sec": 3.4,
     "summary": "示例老师乙老师一个人演示瑜伽体式", "tags": ["老师", "体式"]},
    {"asset_id": "t2", "category": "示例老师乙老师单人体式", "duration_sec": 3.0,
     "summary": "示例老师乙老师单人讲解动作", "tags": ["老师", "讲解"]},
    {"asset_id": "p1", "category": "示例老师乙老师带学员练习", "duration_sec": 3.2,
     "summary": "示例老师乙老师手把手带学员练习", "tags": ["老师", "学员"]},
    {"asset_id": "p2", "category": "示例老师乙老师带学员练习", "duration_sec": 3.5,
     "summary": "示例老师乙老师和学员一起做动作", "tags": ["老师", "学员"]},
    {"asset_id": "phone", "category": "对着手机练习", "duration_sec": 2.0,
     "summary": "居家对着手机跟练", "tags": ["手机", "在家"]},
    {"asset_id": "walk", "category": "利益点/走路背影", "duration_sec": 2.0,
     "summary": "走路背影，体态挺拔", "tags": ["走路", "体态"]},
    {"asset_id": "neck", "category": "痛点/肩颈酸痛", "duration_sec": 2.0,
     "summary": "老师按压肩颈，学员僵硬酸痛", "tags": ["肩颈", "僵硬"]},
    {"asset_id": "face", "category": "痛点/面色暗黄", "duration_sec": 2.0,
     "summary": "面色暗黄、气色差的特写", "tags": ["气色", "脸色"]},
    {"asset_id": "body", "category": "痛点/身材差", "duration_sec": 2.0,
     "summary": "身材差，练很久没效果", "tags": ["身材", "白费"]},
    {"asset_id": "run", "category": "户外运动", "duration_sec": 2.5,
     "summary": "户外跑步，跑得很累", "tags": ["跑步", "户外"]},
    {"asset_id": "dance", "category": "户外运动", "duration_sec": 3.5,
     "summary": "广场舞，一群人跳舞", "tags": ["广场舞", "户外"]},
    {"asset_id": "student", "category": "素人体式/单人练习", "duration_sec": 2.0,
     "summary": "素人一个人在家练动作", "tags": ["素人", "在家"]},
]

PILATES_MATERIALS = [
    {"asset_id": "full1", "category": "利益点/全身", "duration_sec": 3.0,
     "summary": "全身身材展示", "tags": ["全身", "身材"]},
    {"asset_id": "full2", "category": "利益点/全身", "duration_sec": 2.5,
     "summary": "体态挺拔有气质", "tags": ["体态", "气质"]},
    {"asset_id": "waist", "category": "利益点/腰腹", "duration_sec": 2.0,
     "summary": "腰腹紧致有线条", "tags": ["腰腹", "紧致"]},
    {"asset_id": "back", "category": "痛点/腰酸背痛", "duration_sec": 4.0,
     "summary": "久坐久站腰酸背痛", "tags": ["腰酸", "久坐"]},
    {"asset_id": "grid", "category": "多宫格空镜", "duration_sec": 3.0,
     "summary": "多宫格展示多个体式", "tags": ["多宫格", "课程"]},
    {"asset_id": "wei1", "category": "示例老师甲老师单人体式", "duration_sec": 3.5,
     "summary": "示例老师甲老师单人演示普拉提", "tags": ["老师", "体式"]},
    {"asset_id": "wei2", "category": "示例老师甲老师单人体式", "duration_sec": 3.0,
     "summary": "示例老师甲老师单人讲解动作", "tags": ["老师", "讲解"]},
    {"asset_id": "pair1", "category": "示例老师甲老师带学员练习", "duration_sec": 3.3,
     "summary": "示例老师甲老师带学员练习", "tags": ["老师", "学员"]},
    {"asset_id": "pair2", "category": "示例老师甲老师带学员练习", "duration_sec": 3.0,
     "summary": "示例老师甲老师纠正学员动作", "tags": ["老师", "学员"]},
    {"asset_id": "p_phone", "category": "对着手机练习", "duration_sec": 2.5,
     "summary": "随时回放课程、对着手机练", "tags": ["回放", "手机"]},
    {"asset_id": "assist", "category": "助教老师", "duration_sec": 2.8,
     "summary": "助教老师答疑", "tags": ["助教", "答疑"]},
]

CASE_A_DECISIONS = {
    2: {"category": "户外运动", "reason": "跑步伤身"},
    3: {"category": "户外运动", "reason": "广场舞"},
    6: {"category": "痛点/肩颈酸痛", "reason": "肩颈僵硬"},
    7: {"category": "痛点/面色暗黄", "reason": "气色差"},
    8: {"category": "痛点", "reason": "白费功夫"},
    14: {"category": "示例老师乙老师单人体式", "reason": "课程介绍"},
    15: {"category": "示例老师乙老师带学员练习", "reason": "课程介绍"},
    18: {"category": "对着手机练习", "reason": "每天20分钟"},
    19: {"category": "素人体式/单人练习", "reason": "在家跟练"},
    22: {"category": "利益点/走路背影", "reason": "效果"},
    23: {"category": "示例老师乙老师带学员练习", "reason": "手把手教学"},
    24: {"category": "示例老师乙老师单人体式", "reason": "体式讲解"},
}

CASE_B_DECISIONS = {
    2: {"category": "利益点/全身", "reason": "身材效果"},
    3: {"category": "利益点/腰腹", "reason": "腰腹紧致"},
    4: {"category": "利益点/全身", "reason": "体态挺拔"},
    5: {"category": "痛点/腰酸背痛", "reason": "久坐酸痛"},
    10: {"category": "多宫格空镜", "reason": "课程介绍"},
    19: {"category": "示例老师甲老师单人体式", "reason": "老师经验"},
    20: {"category": "示例老师甲老师单人体式", "reason": "线上课堂"},
    21: {"category": "示例老师甲老师带学员练习", "reason": "带学员"},
    24: {"category": "对着手机练习", "reason": "随时回放"},
    25: {"category": "助教老师", "reason": "咨询助教"},
}


def _catalog():
    data = json.loads((ROOT / "config" / "projects.json").read_text(encoding="utf-8"))
    return ProjectCatalog.from_dict(data)


def _plain(text):
    return "".join(ch for ch in text if ch not in "，。！？；、,.!? ")


def _clauses(rows):
    clauses, cursor = [], 0.0
    for index, (raw, duration) in enumerate(rows):
        end = round(cursor + duration, 3)
        clauses.append({"index": index, "raw": raw, "text": _plain(raw),
                        "start_sec": cursor, "end_sec": end, "duration_sec": duration})
        cursor = end
    return clauses


def _case_a_plan(decisions=None, materials=None):
    clauses = _clauses(CASE_A)
    return plan_placement("".join(text for text, _ in CASE_A), clauses[-1]["end_sec"],
                          "瑜伽", materials if materials is not None else YOGA_MATERIALS,
                          decisions=decisions, clauses=clauses, catalog=_catalog(),
                          planner="mimo" if decisions else "rules")


def test_案例A的绿段按大模型判断落到真实分类():
    plan = _case_a_plan(CASE_A_DECISIONS)
    legal = set(_catalog().by_id("瑜伽").category_paths)
    assert plan["planner"] == "mimo"
    assert plan["segments"], "案例 A 应该排出一批空镜"
    assert all(segment["category"] in legal for segment in plan["segments"])
    categories = {segment["category"] for segment in plan["segments"]}
    assert "户外运动" in categories
    assert "痛点/肩颈酸痛" in categories
    assert "痛点/面色暗黄" in categories
    assert "对着手机练习" in categories
    assert "利益点/走路背影" in categories


def test_案例A的保护段和CTA就算模型给了空镜也拦掉():
    decisions = {0: {"category": "痛点", "reason": "模型判错了"}, **CASE_A_DECISIONS}
    plan = _case_a_plan(decisions)
    texts = [segment["text"] for segment in plan["segments"]]
    assert not any(text.startswith("我再说一遍") for text in texts)
    assert not any("点击" in text or "领取" in text for text in texts)
    assert any("保护段" in warning for warning in plan["warnings"])


def test_案例A老师素材最多4条且超出的被丢():
    decisions = {13: {"category": "示例老师乙老师单人体式", "reason": "多给一条"}, **CASE_A_DECISIONS}
    plan = _case_a_plan(decisions)
    teachers = [segment for segment in plan["segments"] if segment["role"] == "teacher"]
    assert len(teachers) == MAX_TEACHER_CLIPS
    assert any("老师类素材" in warning for warning in plan["warnings"])


def test_案例A真人比例不低于50且空镜不超过一半():
    plan = _case_a_plan(CASE_A_DECISIONS)
    assert plan["broll_ratio"] <= 0.50 + 0.0001
    assert plan["face_ratio"] >= 0.50
    assert plan["broll_sec"] <= plan["original_sec"] * 0.50 + 0.001


def test_案例A每句最多两条空镜且区间不重叠():
    plan = _case_a_plan(CASE_A_DECISIONS)
    ordered = sorted(plan["segments"], key=lambda item: item["start_sec"])
    assert ordered
    assert all(segment["end_sec"] - segment["start_sec"] <= MAX_BROLL_SEC + 0.001
               for segment in ordered)
    assert all(left["end_sec"] <= right["start_sec"]
               for left, right in zip(ordered, ordered[1:]))


def test_案例A素材按画面摘要和标签选而不是取第一条():
    plan = _case_a_plan(CASE_A_DECISIONS)
    by_text = {segment["text"]: segment for segment in plan["segments"]}
    assert by_text["肩颈照样僵硬"]["asset_id"] == "neck"
    assert by_text["气色依旧蜡黄"]["asset_id"] == "face"
    assert by_text["别再靠跑2w步"]["asset_id"] == "run"
    assert by_text["跳1小时广场舞来折磨自己了"]["asset_id"] == "dance"
    used = [segment["asset_id"] for segment in plan["segments"]]
    assert len(used) == len(set(used)), "同一条素材不能重复用"


def test_案例A模型给的素材编号生效():
    candidates = material_candidates("瑜伽", YOGA_MATERIALS, _catalog())
    walk = next(item for item in candidates if item["asset_id"] == "walk")
    decisions = {22: {"category": "利益点/走路背影", "material": walk["n"],
                      "reason": "效果"}}
    plan = _case_a_plan(decisions)
    assert [segment["asset_id"] for segment in plan["segments"]] == ["walk"]


def test_案例B普拉提按模型判断装配():
    clauses = _clauses(CASE_B)
    plan = plan_placement("".join(text for text, _ in CASE_B), clauses[-1]["end_sec"],
                          "普拉提", PILATES_MATERIALS, decisions=CASE_B_DECISIONS,
                          clauses=clauses, catalog=_catalog(), planner="mimo")
    legal = set(_catalog().by_id("普拉提").category_paths)
    categories = {segment["category"] for segment in plan["segments"]}
    assert plan["segments"]
    assert all(category in legal for category in categories)
    assert {"利益点/全身", "利益点/腰腹", "痛点/腰酸背痛", "多宫格空镜",
            "对着手机练习", "助教老师"} <= categories
    assert len([s for s in plan["segments"] if s["role"] == "teacher"]) <= MAX_TEACHER_CLIPS
    assert plan["broll_ratio"] <= 0.50 + 0.0001
    assert plan["face_ratio"] >= 0.50


def test_案例B不到1秒的语块不配空镜():
    decisions = {9: {"category": "多宫格空镜", "reason": "我宣布"}}
    clauses = _clauses(CASE_B)
    plan = plan_placement("".join(text for text, _ in CASE_B), clauses[-1]["end_sec"],
                          "普拉提", PILATES_MATERIALS, decisions=decisions,
                          clauses=clauses, catalog=_catalog(), planner="mimo")
    assert plan["segments"] == []
    assert any("不到 1 秒" in warning for warning in plan["warnings"])


def test_超过45秒的语块拆成两条各一半():
    clauses = [
        {"index": 0, "text": "我再说一遍", "raw": "我再说一遍！",
         "start_sec": 0.0, "end_sec": 1.0, "duration_sec": 1.0},
        {"index": 1, "text": "五六十岁的女人", "raw": "五六十岁的女人，",
         "start_sec": 1.0, "end_sec": 2.0, "duration_sec": 1.0},
        {"index": 2, "text": "课程介绍很长的一句", "raw": "课程介绍很长的一句，",
         "start_sec": 2.0, "end_sec": 8.0, "duration_sec": 6.0},
        {"index": 3, "text": "老师完整说话", "raw": "老师完整说话。",
         "start_sec": 8.0, "end_sec": 12.0, "duration_sec": 4.0},
    ]
    plan = plan_placement("我再说一遍！五六十岁的女人，课程介绍很长的一句。老师完整说话。",
                          12.0, "瑜伽", YOGA_MATERIALS,
                          decisions={2: {"category": "示例老师乙老师单人体式", "reason": "课程"}},
                          clauses=clauses, catalog=_catalog(), planner="mimo")
    segments = plan["segments"]
    assert len(segments) == 2
    assert all(segment["end_sec"] - segment["start_sec"] <= MAX_BROLL_SEC for segment in segments)
    assert segments[0]["end_sec"] == segments[1]["start_sec"]
    assert segments[0]["category"] != segments[1]["category"]
    assert plan["planner"] == "mimo"


def test_非法分类被判丢弃():
    clauses = _clauses(CASE_A)
    plan = plan_placement("".join(text for text, _ in CASE_A), clauses[-1]["end_sec"],
                          "瑜伽", YOGA_MATERIALS,
                          decisions={2: {"category": "多宫格空镜", "reason": "瑜伽没有"}},
                          clauses=clauses, catalog=_catalog(), planner="mimo")
    assert plan["segments"] == []
    assert any("合法分类" in warning for warning in plan["warnings"])


def test_规则兜底也能产出合法方案():
    plan = _case_a_plan()
    legal = set(_catalog().by_id("瑜伽").category_paths)
    assert plan["planner"] == "rules"
    assert plan["segments"], "规则兜底也应该排得出空镜"
    assert all(segment["category"] in legal for segment in plan["segments"])
    assert plan["broll_ratio"] <= 0.50 + 0.0001
    texts = [segment["text"] for segment in plan["segments"]]
    assert not any(text.startswith("我再说一遍") or text.startswith("五六十岁") for text in texts)
    assert all(segment["end_sec"] - segment["start_sec"] <= MAX_BROLL_SEC + 0.001
               for segment in plan["segments"])


def test_没有素材时返回空方案和中文提示():
    plan = plan_placement("我再说一遍！先别急。肩颈照样僵硬。", 10, "瑜伽", [])
    assert plan["segments"] == []
    assert plan["face_ratio"] == 1.0
    assert plan["warnings"]


def test_候选素材每个分类最多4条并带摘要标签():
    extra = [{"asset_id": f"pain{index}", "category": "痛点/肩颈酸痛",
              "duration_sec": 2.0, "summary": f"肩颈画面{index}", "tags": ["肩颈"]}
             for index in range(6)]
    candidates = material_candidates("瑜伽", YOGA_MATERIALS + extra, _catalog())
    legal = set(_catalog().by_id("瑜伽").category_paths)
    counts = {}
    for item in candidates:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    assert all(count <= 4 for count in counts.values())
    assert counts["痛点/肩颈酸痛"] == 4
    assert [item["n"] for item in candidates] == list(range(1, len(candidates) + 1))
    assert all(item["category"] in legal for item in candidates)
    neck = next(item for item in candidates if item["asset_id"] == "neck")
    assert neck["summary"] and neck["tags"] == ["肩颈", "僵硬"]


def test_分类角色按配置推导():
    catalog = _catalog()
    yoga = catalog.by_id("瑜伽")
    pilates = catalog.by_id("普拉提")
    assert role_of("痛点/肩颈酸痛", yoga) == "pain"
    assert role_of("利益点/走路背影", yoga) == "benefit"
    assert role_of("户外运动", yoga) == "outdoor"
    assert role_of("助教老师", yoga) == "assistant"
    assert role_of("示例老师乙老师单人体式", yoga) == "teacher"
    assert role_of("多宫格空镜", pilates) == "teacher"
    assert role_of("素人体式/单人练习", yoga) == "student"
