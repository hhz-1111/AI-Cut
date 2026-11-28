"""文案纠错：原片大类与文案明显冲突时，该换到哪个大类。

只放"纠错"的规则和关键词；文案理解（读谁说谁、推荐分类）还在 copy_reading。
拆出来是因为 copy_reading 已经顶到 400 行上限，而纠错本身是独立的一件事。
"""

TEACHER = "老师本人"

#: 文案说老师本人 + 这些意图时：老师类排最前，再排通用关键词分类。
TEACHER_GUIDE_INTENTS = frozenset({"跟练方式", "动作教学", "其他"})

#: 这些意图下原片只是户外场地、文案在讲别的：按文案纠错。
OUTDOOR_INTENTS = frozenset({"效果展示", "跟练方式", "动作教学", "其他"})

_OUTDOOR_WORDS = ("户外", "跑步", "广场舞", "跳操", "散步")

GRID_WORDS = ("多宫格", "分屏")

#: 说助教/学员/团队时用来找对应分类的词。
_STAFF_WORDS = ("助教", "学员", "团队", "同事")


def _follow_correction(reading, source_category: str, project) -> str:
    """文案在说学员/助教在家对着手机跟练、原片却是别的大类：改到「对着手机」类。

    2026-11-22 用户口径：这句话的意思就是"手机跟练"，不能因为候选里素人素材多
    就默认配素人。只在文案明确是学员跟练时纠，别的不动。
    """
    if reading.subject != "学员/助教" or reading.intent != "跟练方式":
        return ""
    if "手机" in source_category:
        return ""
    for name in reading.categories:
        if "手机" in name and project.is_category(name):
            return name
    return ""


def _teacher_correction(reading, source_category: str, project) -> str:
    """文案在说老师本人、原片却抓的素人/手机/户外：改到第一个老师类分类。"""
    if reading.subject != TEACHER or reading.intent not in TEACHER_GUIDE_INTENTS:
        return ""
    if project.is_teacher_category(source_category):
        return ""
    for name in reading.categories:
        if project.is_teacher_category(name):
            return name
    return ""


def _effect_correction(reading, source_category: str, project) -> str:
    """文案在讲效果、原片又不是利益点类：改到第一个利益点类（source 在候选里也照纠）。"""
    if reading.intent != "效果展示" or not reading.categories:
        return ""
    if "利益点" in source_category or "利益点" in project.note_of(source_category):
        return ""
    for name in reading.categories:
        if "利益点" in name or "利益点" in project.note_of(name):
            return name
    return ""


def _outdoor_correction(reading, source_category: str, project) -> str:
    """原片只是户外场地、文案在讲别的：按文案第一个分类纠错（没别的分类就不改）。"""
    if reading.intent not in OUTDOOR_INTENTS or not _is_outdoor(source_category):
        return ""
    others = [name for name in reading.categories if name != source_category]
    return others[0] if others else ""


#: 这些意图下不配"老师/助教出镜类"（除非文案自己点名老师/助教/教学）。
#: 2026-11-26 用户口径：「体态轻盈，浑身充满活力」这种展示效果的文案，
#: 配成了老师带学员的空镜 —— 讲身体变化/状态时该配展示身材/体态的画面。
_NO_TEACHER_INTENTS = frozenset({"效果展示"})
#: 文案里出现这些词，说明这一段本身就在说老师/教学，老师出镜类是对的，不挡。
_TEACHER_SUBJECT_WORDS = ("老师", "教练", "助教", "学员", "教学", "教动作",
                          "带我", "跟我")


def blocked_categories(reading, copy_text: str, project) -> set[str]:
    """这段文案要挡掉哪些分类的素材（只挡"老师/助教出镜类"，不是硬砍整池）。

    只对"讲效果"的文案生效：说身材/体态/状态时，观众要看的是人练完的样子，
    不是老师上课的画面。文案自己点名老师/助教/教学时不挡。
    """
    if reading is None or project is None:
        return set()
    if reading.intent not in _NO_TEACHER_INTENTS:
        return set()
    if reading.subject in (TEACHER, "学员/助教"):
        return set()
    text = "".join(str(copy_text or "").split())
    if any(word in text for word in _TEACHER_SUBJECT_WORDS):
        return set()
    return {category.name for category in project.categories
            if "老师" in category.name or "助教" in category.name}


def _is_outdoor(category: str) -> bool:
    return any(word in category for word in _OUTDOOR_WORDS)


def _first_category(project, words, plain: bool = False) -> str:
    """按名字关键词找第一个分类；plain=True 时跳过老师类（"说助教"不能换到老师带学员）。"""
    for category in project.categories:
        if plain and project.is_teacher_category(category.name):
            continue
        if any(word in category.name for word in words):
            return category.name
    return ""
