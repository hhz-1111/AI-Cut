"""数字人按文案排空镜：大模型判断为主，本地规则只做校验和兜底。

纯函数：只读素材行，不碰文件、不调模型（模型调用在 service 层）。
素材分类必须落在 config/projects.json 登记过的真实路径上。
"""

import re
from dataclasses import dataclass, field

from ..video.category_tree import parent_of

MAX_BROLL_SEC = 4.5
MIN_BROLL_SEC = 1.0
MAX_BROLL_RATIO = 0.50
MIN_FACE_RATIO = 0.50
MAX_TEACHER_CLIPS = 4
MAX_CLIPS_PER_CLAUSE = 2
CANDIDATES_PER_CATEGORY = 4
PROTECTED_HEAD_CLAUSES = 2

DROP_CHARS = "，。！？；：、,.!?;:…—～~“”‘’\"'（）()【】《》<> \t\r\n"

INTRO_WORDS = ("大家好", "我是", "我叫", "创始人", "讲师", "运动员", "从事", "深耕")
CTA_WORDS = ("点击", "领取", "报名", "名额", "链接", "放送", "赶紧", "马上", "别错过", "别再犹豫", "别犹豫", "发到您", "发到你")
PAIN_WORDS = ("肩颈", "僵硬", "气色", "脸色", "蜡黄", "腰酸", "腰背", "久坐", "酸痛",
              "白费", "膝盖", "关节", "肚子", "肥胖", "头晕", "头疼", "胸闷", "妈妈臀", "腿粗")
BENEFIT_WORDS = ("紧致", "挺拔", "线条", "体态", "效果", "通透", "柔软", "舒展",
                 "纤细", "轻盈", "气色好", "身材", "看得见")
OUTDOOR_WORDS = ("跑步", "跑2", "2w步", "广场舞", "跳操", "散步", "公里", "步")
ASSISTANT_WORDS = ("助教",)
REPLAY_WORDS = ("回放", "随时", "跟着练", "在家", "练习")
TIME_WORDS = ("每天", "分钟")
SIMPLE_WORDS = ("零基础", "简单", "轻松", "学得会", "容易", "有没有基础")
COURSE_WORDS = ("课程", "精品课", "教学", "讲解", "体式", "经验", "课堂", "线上", "天", "教授")

RULE_ORDER = (
    (OUTDOOR_WORDS, "outdoor", "提到跑步/广场舞，配户外运动画面"),
    (ASSISTANT_WORDS, "assistant", "提到助教，配助教老师画面"),
    (REPLAY_WORDS, "replay", "回放/跟练句，配对着手机练习"),
    (TIME_WORDS, "time", "时间句，配对着手机练习"),
    (SIMPLE_WORDS, "simple", "零基础/简单句，配素人练习"),
    (COURSE_WORDS, "course", "课程/教学句，配老师画面"),
    (PAIN_WORDS, "pain", "痛点句，配不适画面"),
    (BENEFIT_WORDS, "benefit", "效果/利益点句，配展示画面"),
)


def legal_categories(catalog, project_id: str, materials=()) -> tuple[str, ...]:
    """这个项目登记过的分类路径；没有配置时退回素材行里出现过的分类。"""
    project = catalog.by_id(project_id) if catalog is not None else None
    if project is not None and project.category_paths:
        return tuple(project.category_paths)
    return tuple(sorted({str(row.get("category") or "") for row in materials
                         if str(row.get("category") or "")}))


def material_candidates(project_id: str, materials: list[dict], catalog) -> list[dict]:
    """给大模型看的候选素材：每个合法分类最多 4 条，带画面摘要和标签。"""
    candidates: list[dict] = []
    for category in legal_categories(catalog, project_id, materials):
        rows = [row for row in materials
                if str(row.get("category") or "") == category][:CANDIDATES_PER_CATEGORY]
        for row in rows:
            candidates.append({
                "n": len(candidates) + 1,
                "asset_id": str(row.get("asset_id") or ""),
                "category": category,
                "duration_sec": round(float(row.get("duration_sec") or 0), 2),
                "summary": str(row.get("summary") or ""),
                "tags": [str(tag) for tag in row.get("tags") or []],
            })
    return candidates


def role_of(category: str, project=None) -> str:
    """分类 → 语义角色；老师身份由项目配置定（分类名里不带“老师”也算）。"""
    top = parent_of(category)
    if "痛点" in top:
        return "pain"
    if "利益点" in top:
        return "benefit"
    if "户外" in top:
        return "outdoor"
    if "助教" in top:
        return "assistant"
    if "多宫格" in top or (project is not None and project.is_teacher_category(top)):
        return "teacher"
    return "student"


def plan_placement(text: str, duration_sec: float, project_id: str,
                   materials: list[dict], *, decisions=None, clauses=None,
                   catalog=None, planner: str = "rules") -> dict:
    """按大模型判断装配方案；没有 decisions 时走规则兜底。"""
    total = max(0.1, float(duration_sec or 0.1))
    rows = list(clauses) if clauses else _timed_clauses(text, total)
    project = catalog.by_id(project_id) if catalog is not None else None
    builder = _Builder(total=total, project_id=project_id, project=project,
                       legal=legal_categories(catalog, project_id, materials),
                       materials=list(materials),
                       candidates=material_candidates(project_id, materials, catalog))
    if decisions:
        _assemble_decisions(builder, rows, decisions)
    else:
        _assemble_rules(builder, rows)
    segments = sorted(builder.segments, key=lambda item: item["start_sec"])
    broll_sec = min(total, round(sum(item["end_sec"] - item["start_sec"]
                                     for item in segments), 3))
    face_ratio = max(0.0, 1.0 - broll_sec / total)
    warnings = list(builder.warnings)
    if not segments:
        warnings.append("没有找到既有空镜意义、又有可用素材的句子，先不加空镜")
    return {
        "project_id": project_id,
        "original_sec": round(total, 3),
        "broll_sec": round(broll_sec, 3),
        "face_ratio": round(face_ratio, 4),
        "broll_ratio": round(1.0 - face_ratio, 4),
        "segments": segments,
        "warnings": warnings,
        "planner": planner,
    }


def _assemble_decisions(builder, clauses: list[dict], decisions: dict) -> None:
    for index, clause in enumerate(clauses):
        decision = decisions.get(index)
        if not isinstance(decision, dict):
            continue
        text = str(clause.get("text") or "")
        if _protected(index, text):
            builder.warnings.append(f"「{_short(text)}」是保护段，模型给了空镜也拦掉")
            continue
        category = str(decision.get("category") or "")
        if category:
            builder.add_clause(clause, category, str(decision.get("reason") or "大模型判断"),
                               split=int(decision.get("split") or 1),
                               material_n=int(decision.get("material") or 0))


def _assemble_rules(builder, clauses: list[dict]) -> None:
    for index, clause in enumerate(clauses):
        text = str(clause.get("text") or "")
        if _protected(index, text):
            continue
        rule = _rule_of(text)
        if rule is None:
            continue
        slot, reason = rule
        category = _rule_category(slot, text, builder)
        duration = float(clause.get("end_sec") or 0) - float(clause.get("start_sec") or 0)
        if category:
            builder.add_clause(clause, category, reason,
                               split=2 if duration > MAX_BROLL_SEC else 1)


def _rule_of(text: str):
    """规则兜底的关键词分类：返回 (语义槽, 中文理由)；认不出返回 None。"""
    for words, slot, reason in RULE_ORDER:
        if any(word in text for word in words):
            return slot, reason
    return None


def _rule_category(slot: str, text: str, builder) -> str:
    legal = builder.legal
    if slot == "outdoor":
        return _find(legal, "户外运动")
    if slot == "assistant":
        return _find(legal, "助教")
    if slot == "pain":
        return _child_of(legal, _find(legal, "痛点"), text)
    if slot == "benefit":
        return _child_of(legal, _find(legal, "利益点"), text)
    if slot == "course":
        return _course_category(text, builder.project, legal)
    if slot in ("replay", "time"):
        return _find(legal, "对着手机练习") or _find(legal, "素人体式")
    if slot == "simple":
        return _child_of(legal, _find(legal, "素人体式"), text) or _find(legal, "素人体式")
    return ""


@dataclass
class _Builder:
    total: float
    project_id: str
    project: object
    legal: tuple[str, ...]
    materials: list[dict]
    candidates: list[dict]
    segments: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    used: list[str] = field(default_factory=list)
    broll_sec: float = 0.0
    teacher_count: int = 0

    def add_clause(self, clause: dict, category: str, reason: str,
                   split: int = 1, material_n: int = 0) -> None:
        start = float(clause.get("start_sec") or 0)
        end = float(clause.get("end_sec") or 0)
        text = str(clause.get("text") or "")
        if end - start < MIN_BROLL_SEC:
            self.warnings.append(f"「{_short(text)}」不到 {MIN_BROLL_SEC:g} 秒，不配空镜")
            return
        pieces = _pieces(start, end, text, split)
        categories = _split_categories(category, len(pieces), self.project, self.legal)
        for index, piece in enumerate(pieces):
            self._add_piece(piece, categories[index], reason,
                            material_n if index == 0 else 0)

    def _add_piece(self, piece: dict, category: str, reason: str,
                   material_n: int = 0) -> None:
        if not category or (self.legal and category not in self.legal):
            self.warnings.append(f"分类「{category}」不是这个项目的合法分类，跳过")
            return
        if self.broll_sec + piece["duration"] > self.total * MAX_BROLL_RATIO + 0.001:
            self.warnings.append(f"「{_short(piece['text'])}」加上会超过空镜一半，先不配")
            return
        role = role_of(category, self.project)
        if role == "teacher" and self.teacher_count >= MAX_TEACHER_CLIPS:
            self.warnings.append(f"老师类素材已经 {MAX_TEACHER_CLIPS} 条了，这段不再加老师画面")
            return
        asset = _pick_material(category, piece["text"], self.materials, self.used,
                               piece["duration"], self.candidates, material_n)
        if asset is None:
            self.warnings.append(
                f"「{_short(piece['text'])}」在「{category}」里没找到没用过的素材")
            return
        self.segments.append({
            "start_sec": round(piece["start"], 3),
            "end_sec": round(piece["end"], 3),
            "text": piece["text"],
            "category": category,
            "asset_id": str(asset.get("asset_id") or ""),
            "role": role,
            "reason": reason,
        })
        self.used.append(str(asset.get("asset_id") or ""))
        self.broll_sec += piece["duration"]
        if role == "teacher":
            self.teacher_count += 1


def _pieces(start: float, end: float, text: str, split: int) -> list[dict]:
    """按硬规则切镜头：>4.5s 必须拆两条，<1s 不配。"""
    duration = end - start
    count = MAX_CLIPS_PER_CLAUSE if duration > MAX_BROLL_SEC else max(1, min(2, int(split or 1)))
    if count == 2 and duration / 2 < MIN_BROLL_SEC:
        count = 1
    if count == 1:
        return [{"start": start, "end": end, "text": text, "duration": duration}]
    half = duration / 2
    cut = _half_cut(text)
    return [{"start": start, "end": start + half, "text": text[:cut], "duration": half},
            {"start": start + half, "end": end, "text": text[cut:], "duration": half}]


def _half_cut(text: str) -> int:
    """在中间附近找标点切，找不到就对半切。"""
    middle = max(1, len(text) // 2)
    for offset in range(0, middle):
        for position in (middle - offset, middle + offset):
            if 0 < position < len(text) and text[position - 1] in "，、。！？；":
                return position
    return middle


def _split_categories(category: str, count: int, project, legal) -> tuple[str, ...]:
    """一句话两条时，老师素材换一种类型，别把同类堆两句。"""
    if count < 2 or not category:
        return (category,)
    partner = _partner_category(category, project, legal)
    return (category, partner or category)


def _partner_category(category: str, project, legal) -> str:
    teachers = _teacher_categories(project, legal)
    top = parent_of(category)
    if top in teachers:
        following = teachers[teachers.index(top) + 1:]
        if following:
            return following[0]
        return _find(legal, "多宫格")
    if "多宫格" in top:
        return teachers[0] if teachers else ""
    return ""


def _teacher_categories(project, legal) -> tuple[str, ...]:
    if project is None:
        return tuple(path for path in legal if "老师" in path and "助教" not in path)
    return tuple(path for path in legal if project.is_teacher_category(path))


def _course_category(text: str, project, legal) -> str:
    teachers = _teacher_categories(project, legal)
    if not teachers:
        return _find(legal, "多宫格")
    hands_on = ("手把手", "带", "学员", "互动")
    if any(word in text for word in hands_on) and len(teachers) > 1:
        return teachers[1]
    return teachers[0]


def _find(legal, *names) -> str:
    for name in names:
        if name in legal:
            return name
    for name in names:
        for path in legal:
            if path.startswith(name + "/") or name in path:
                return path
    return ""


def _child_of(legal, parent: str, text: str) -> str:
    """在父分类的子分类里按字面重合挑一个更贴的；挑不出就用父分类。"""
    if not parent:
        return ""
    children = [path for path in legal if path.startswith(parent + "/")]
    if not children:
        return parent
    scored = [(sum(1 for char in path.split("/")[-1] if char in text), path)
              for path in children]
    score, best = max(scored)
    return best if score >= 2 else parent


def _pick_material(category: str, text: str, materials: list[dict], used: list[str],
                   need_sec: float, candidates: list[dict], material_n: int = 0):
    """先认模型给的编号（分类对得上才用），否则按句子和画面摘要的重合度挑。"""
    if material_n:
        row = next((item for item in candidates if item.get("n") == material_n), None)
        if (row is not None and _compatible(row["category"], category)
                and row.get("asset_id") not in used):
            return row
    rows = [row for row in materials
            if str(row.get("asset_id") or "")
            and str(row.get("asset_id") or "") not in used
            and _compatible(str(row.get("category") or ""), category)]
    if not rows:
        return None
    return max(rows, key=lambda row: _material_score(row, text, need_sec))


def _material_score(row: dict, text: str, need_sec: float) -> tuple:
    blob = f"{row.get('summary') or ''} {'、'.join(str(tag) for tag in row.get('tags') or [])}"
    duration = float(row.get("duration_sec") or 0)
    return (1 if duration >= need_sec else 0, round(_overlap(text, blob), 4),
            -abs(duration - need_sec))


def _overlap(text: str, blob: str) -> float:
    want = {char for char in str(text) if char.strip()}
    got = {char for char in str(blob) if char.strip()}
    return len(want & got) / max(1, len(got))


def _compatible(row_category: str, category: str) -> bool:
    return row_category == category or row_category.startswith(category + "/") \
        or category.startswith(row_category + "/")


def _protected(index: int, text: str) -> bool:
    if index < PROTECTED_HEAD_CLAUSES:
        return True
    if any(word in text for word in INTRO_WORDS):
        return True
    return any(word in text for word in CTA_WORDS)


def _timed_clauses(text: str, total: float) -> list[dict]:
    """没传 clauses 时的兜底切句：按标点切语块，按去标点后的字宽分时长。"""
    raw = [item.strip() for item in re.split(r"(?<=[。！？；，、])", str(text or ""))
           if item.strip()]
    weights = [max(1, len(_plain(item))) for item in raw]
    unit = total / sum(weights) if weights else 0.0
    clauses: list[dict] = []
    cursor = 0.0
    for index, item in enumerate(raw):
        end = cursor + weights[index] * unit
        clauses.append({"index": index, "raw": item, "text": _plain(item),
                        "start_sec": cursor, "end_sec": end,
                        "duration_sec": end - cursor})
        cursor = end
    return clauses


def _plain(text: str) -> str:
    return "".join(char for char in str(text) if char not in DROP_CHARS)


def _short(text: str) -> str:
    return str(text)[:12]
