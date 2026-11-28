"""数字人排空镜的 MIMO 提示词，以及模型决策的解析校验（纯函数）。

大模型负责判断"这句要不要空镜、是什么分类"，这里只负责把规则和候选素材
说清楚，并把模型回的 JSON 校验成放心能用的 decisions。
"""

from .placement import legal_categories

PROMPT_VERSION = "1"

ROLE_NOTE = """## 你是谁
你是短视频口播课的后期剪辑师。画面上是数字人在讲整段口播，你决定哪几句盖上空镜画面、盖什么素材。
剪辑原则：老师完整说话是主画面；只有这句话有画面意义才加空镜；真人比例是结果，不是目标，不许硬凑。"""

RULES_NOTE = """## 用户定的红/绿/黑
红（一律不配空镜，不要写进判断）：
- 营销开头前 2 个语块；
- 自我介绍整句（含“大家好/我是/我叫/创始人/讲师/运动员/从事/深耕”）；
- 所有 CTA（点击/领取/报名/名额/链接/放送/赶紧/马上/别错过/别再犹豫/发到手机上）。
绿（有画面意义才配）：
- 痛点：哪里痛、哪里不舒服、体态差；
- 利益点：练完的效果、身材、体态、好看；
- 户外运动：跑步、广场舞、跳操、散步；
- 课程/教学：介绍课程、老师经验、手把手教学、体式讲解；
- 跟练/时间/简单：每天几分钟、在家跟着练、随时回放、零基础；
- 助教：咨询助教老师。
黑（不配）：老师在完整说话、没有画面意义的过渡句。

## 硬规则
- 一句话最多 2 条空镜；单条最多 4.5 秒；超过 4.5 秒的语块必须拆成两条（各一半时长）；
- 单条不到 1 秒不配；
- 老师类素材（老师单人、老师带学员、多宫格）全片最多 4 条，同一句不要堆三种；
- 全片空镜总时长不超过 50%（真人 ≥50%）；
- 同一条素材不要用两次。"""

CASE_A = (
    ("别再靠跑2w步 / 跳1小时广场舞", "户外运动"),
    ("肩颈照样僵硬", "痛点/肩颈酸痛"),
    ("气色依旧蜡黄", "痛点/面色暗黄"),
    ("完全是白费功夫", "痛点"),
    ("每天20分钟 / 在家跟着练", "对着手机练习"),
    ("效果也能看得见", "利益点/走路背影"),
    ("调养气色+疏通经络的瑜伽精品课（6.36 秒，两个语块各一条）", "@老师单人+带学员"),
    ("手把手教学+每个体式拆分讲解（4.32 秒，两个语块各一条）", "@带学员+多宫格"),
    ("再这么练下去 / 听我的（黑：老师真人说话，不加）", ""),
)

CASE_B = (
    ("练完普拉提身材多好 / 腰腹紧致 / 体态挺拔", "利益点/全身"),
    ("还能放松久坐久站的酸痛肌肉", "痛点/腰酸背痛"),
    ("我宣布，把我的5天美体普拉提课程（3.86 秒）", "多宫格空镜"),
    ("17年经验+线上课堂+毫无保留（7.04 秒，两个语块各一条）", "@老师单人+带学员"),
    ("随时回放课程练习", "对着手机练习"),
    ("咨询我们的助教老师", "助教老师"),
    ("哈喽大家好 / 我是国家一级运动员示例老师甲（红：不配）", ""),
)


def build_prompt(catalog, project_id: str, clauses: list[dict],
                 candidates: list[dict]) -> str:
    """给 MIMO 的完整提示词：角色 + 红绿黑 + 分类说明 + 逐句语块 + 候选素材 + 案例 + 输出格式。"""
    project = catalog.by_id(project_id) if catalog is not None else None
    legal = legal_categories(catalog, project_id)
    sections = [
        ROLE_NOTE,
        RULES_NOTE,
        _categories_note(project, legal),
        _clauses_note(clauses),
        _candidates_note(candidates),
        _cases_note(project, legal),
        _output_note(len(clauses), len(candidates)),
    ]
    return "\n\n".join(section for section in sections if section)


def _categories_note(project, legal) -> str:
    lines = ["## 这个项目合法的分类（category 必须一字不差取自这里，不许自己造）"]
    for path in legal:
        note = project.note_of(path) if project is not None else ""
        if not note and project is not None and "/" in path:
            note = project.note_of(path.split("/")[0])
        lines.append(f"- {path}：{note or '沿用父分类的画面说明'}")
    return "\n".join(lines)


def _clauses_note(clauses: list[dict]) -> str:
    lines = ["## 逐句语块（编号 | 起-止秒 | 时长 | 原文）"]
    for index, clause in enumerate(clauses):
        start = float(clause.get("start_sec") or 0)
        end = float(clause.get("end_sec") or 0)
        lines.append(f"[{index}] {start:.2f}-{end:.2f}（{end - start:.2f} 秒）："
                     f"{clause.get('text') or clause.get('raw') or ''}")
    return "\n".join(lines)


def _candidates_note(candidates: list[dict]) -> str:
    lines = ["## 候选素材（编号 | 分类 | 时长 | 画面在演什么 | 标签）"]
    for item in candidates:
        tags = "、".join(item.get("tags") or []) or "没标"
        lines.append(f"#{item.get('n')} {item.get('category')} | "
                     f"{float(item.get('duration_sec') or 0):.2f} 秒 | "
                     f"画面：{item.get('summary') or '没画像'} | 标签：{tags}")
    return "\n".join(lines)


def _cases_note(project, legal) -> str:
    lines = ["## 用户给的逐句案例（学剪辑思路，不是硬规则；分类按本项目换成合法路径）"]
    for title, rows in (("案例 A · 瑜伽（真人 56%）", CASE_A),
                        ("案例 B · 普拉提（真人 58.6%）", CASE_B)):
        lines.append(title)
        for text, intended in rows:
            lines.append(f"- 「{text}」→ {_example_target(intended, project, legal)}")
    return "\n".join(lines)


def _example_target(intended: str, project, legal) -> str:
    if not intended:
        return "不加空镜（黑：老师真人说话）"
    if intended.startswith("@"):
        return _teacher_target(intended, project, legal)
    return _fit_path(intended, legal) or "（本项目没有这个分类，别硬配相近的）"


def _teacher_target(intended: str, project, legal) -> str:
    teachers = _teacher_names(project, legal)
    if not teachers:
        return "（本项目没有登记老师分类，不加）"
    single = teachers[0]
    pair = teachers[1] if len(teachers) > 1 else teachers[0]
    if "多宫格" in intended:
        multi = _fit_path("多宫格空镜", legal)
        return f"{pair} + {multi}（各一半）" if multi else f"{pair} + {single}（各一半）"
    return f"{single} + {pair}（各一半）"


def _teacher_names(project, legal) -> tuple[str, ...]:
    if project is not None:
        names = tuple(path for path in legal if project.is_teacher_category(path))
    else:
        names = tuple(path for path in legal if "老师" in path and "助教" not in path)
    return names


def _fit_path(intended: str, legal) -> str:
    if intended in legal:
        return intended
    for path in legal:
        if path.startswith(intended + "/") or intended.startswith(path + "/"):
            return path
    parent = intended.split("/")[0]
    return parent if parent in legal else ""


def _output_note(clause_count: int, candidate_count: int) -> str:
    return f"""## 你要交的判断（只回一个 JSON，不要解释、不要代码块）
{{"plan": [{{"clause": 2, "broll": true, "category": "户外运动", "split": 1,
           "material": 3, "reason": "这句在说跑步伤身，配户外跑步画面"}}]}}

- clause：语块编号，范围 0 到 {clause_count - 1}；不需要空镜的语块直接不要写。
- category：必须一字不差来自上面的合法分类。
- split：1 或 2。语块超过 4.5 秒必须写 2（拆两半）；没超过又觉得值得拆也可以写 2。
- material：候选素材编号（1 到 {candidate_count}），或者省略，让我按分类和画面描述挑。
- reason：一句话，说清这句在讲什么、为什么配这个画面。"""


def parse_decisions(data, clauses: list[dict], project_id: str, catalog,
                    candidate_count: int) -> tuple[dict, list[str]]:
    """校验模型回的 JSON：编号/分类/split/素材不合法都丢掉，并给中文 warning。"""
    decisions: dict[int, dict] = {}
    warnings: list[str] = []
    plan = data.get("plan") if isinstance(data, dict) else None
    if not isinstance(plan, list):
        return decisions, warnings
    legal = legal_categories(catalog, project_id)
    for item in plan:
        if not isinstance(item, dict):
            continue
        index = item.get("clause")
        if not isinstance(index, int) or not 0 <= index < len(clauses):
            warnings.append(f"模型给了不存在的语块编号「{index}」，丢掉这条判断")
            continue
        if index in decisions:
            warnings.append(f"语块 {index} 模型给了两次，只留第一次")
            continue
        category = str(item.get("category") or "").strip()
        if item.get("broll") is False or not category:
            continue
        if legal and category not in legal:
            warnings.append(f"「{category}」不在「{project_id}」的合法分类里，丢掉这条判断")
            continue
        split = item.get("split", 1)
        if split not in (1, 2):
            warnings.append(f"语块 {index} 的 split「{split}」不合法（只能 1 或 2），丢掉")
            continue
        material = _material_of(item.get("material"), candidate_count, index, warnings)
        decisions[index] = {"category": category, "split": split, "material": material,
                            "reason": str(item.get("reason") or "")[:120]}
    return decisions, warnings


def _material_of(material, candidate_count: int, index: int, warnings: list[str]):
    if material is None:
        return None
    if isinstance(material, int) and 1 <= material <= candidate_count:
        return material
    warnings.append(f"语块 {index} 的素材编号「{material}」超出候选范围，改成按分类挑")
    return None


def decisions_ok(data) -> bool:
    """ask_json 的 check：plan 是非空数组，每项都带 clause 编号。"""
    if not isinstance(data, dict):
        return False
    plan = data.get("plan")
    if not isinstance(plan, list) or not plan:
        return False
    return all(isinstance(item, dict) and isinstance(item.get("clause"), int)
               for item in plan)
