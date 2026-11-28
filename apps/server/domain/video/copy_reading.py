"""文案理解：每段口播在说谁、在说什么、更该配哪类画面。

原片思路只说"剪辑师这一镜配了什么"，看不出这段在说谁、是不是在教动作；
所以配镜 = 原片思路 + 文案语义。这里只做"读"/"映射"，不调模型、不碰文件；
模型在 infra 问，规则兜底也在这里，两边产出同一个 CopyReading。规则可解释、可单测。
"""

from dataclasses import dataclass

#: 规则版本。关键词表/映射一改就 +1，让"模型兜底"的缓存跟着失效。
#: 2026-11-22 +1：新增"助教老师先判学员/助教"和"学员跟练纠到对着手机"两条。
#: 2026-11-26 +1：空文案不再借用前后句的主语；"在家/手机/回放"这类跟练词判用户。
RULE_VERSION = "9"

from .copy_correction import (
    GRID_WORDS,
    OUTDOOR_INTENTS,
    TEACHER,
    TEACHER_GUIDE_INTENTS,
    _OUTDOOR_WORDS,
    _STAFF_WORDS,
    _effect_correction,
    _first_category,
    _follow_correction,
    _outdoor_correction,
    _teacher_correction,
)

#: 这段话在说谁。配镜的硬约束：说老师本人就不能配助教/素人。
SUBJECTS = ("老师本人", "学员/助教", "用户", "课程/价格", "不明确")
USER = "用户"

#: 这段话在说什么。决定优先配哪类画面。
INTENTS = ("老师资历", "动作汇总", "动作教学", "效果展示", "痛点缓解",
           "跟练方式", "价格课程", "对比", "学员见证", "其他")

#: 说"谁"的意图：这些意图下，subject 是硬约束，不能随便配别人。
TEACHER_INTENTS = frozenset({"老师资历", "动作教学", "动作汇总", "其他"})

#: 意图 → 分类名/说明里出现这些词就优先（顺序即优先级，不写死分类名）。
INTENT_KEYWORDS = {
    "效果展示": ("利益点", "身材", "体态", "状态", "展示"),
    "痛点缓解": ("痛点", "酸痛", "不适", "赘肉", "腿", "体态", "肥胖", "不健康"),
    "跟练方式": ("对着手机", "居家", "手机", "跟练", "素人体式", "素人"),
    "动作教学": ("体式", "老师", "跟练", "素人", "讲解", "示范", "教学"),
}

#: 列举动作/体式时优先多宫格（用户点名的"九宫格体式"）。
#: 词表在 copy_correction（和纠错一起用）。

_TEACHER_WORDS = ("从事", "行业", "十多年", "十几年", "多年", "教龄", "从业",
                  "经验", "老师", "教练", "教了", "专业")
_USER_WORDS = ("你", "你们", "姐妹们")
_SUMMARY_WORDS = ("很多", "这些", "各种", "好几", "几套", "几个动作", "总结",
                  "汇总", "分享给大家", "体式", "干货", "合集", "一套")
_EFFECT_WORDS = ("瘦", "紧致", "凹凸", "体态", "身材", "线条", "变化", "挺拔", "舒展", "轻盈")
_PAIN_WORDS = ("酸痛", "不适", "久坐", "肩颈", "腰", "膝盖", "缓解", "僵硬", "劳损")
_FOLLOW_WORDS = ("在家", "手机", "随时", "回放", "跟着我", "跟练", "空腹",
                 "不用跑", "不用跳")
_PRICE_WORDS = ("价格", "优惠", "多少钱", "学费", "费用", "报价", "元", "块")
#: 报名/课程/领取是行动号召，不是报价；不能据此把原片大类纠成「利益点」。
_SIGNUP_WORDS = ("报名", "领取", "课程", "私信", "链接", "购买", "下单", "咨询")
_COMPARE_WORDS = ("跑步", "跳操", "广场舞", "撸铁")
_WITNESS_WORDS = ("学员", "姐妹", "反馈", "见证", "好评")
_TEACH_WORDS = ("教", "动作", "练习", "怎么做", "学", "带你")

#: 这些意图下，"说的是用户"才意味着要配素人/居家跟练；
#: 讲效果/痛点/对比/价格时，按事情本身配（不能被"你"带跑偏）。
USER_INTENTS = frozenset({"跟练方式", "动作教学", "其他", "学员见证"})


@dataclass(frozen=True)
class CopyWindow:
    """一段要配镜的口播：这一段 + 前后各一句 + 原片这一镜的画面/思路。"""

    text: str
    before: str = ""
    after: str = ""
    scene: str = ""
    strategy: str = ""

    @property
    def context_text(self) -> str:
        return "".join(part for part in (self.before, self.text, self.after) if part)

    def to_dict(self) -> dict:
        return {"text": self.text, "before": self.before, "after": self.after,
                "scene": self.scene, "strategy": self.strategy}


@dataclass(frozen=True)
class CopyReading:
    """一段口播的理解结果。categories 是**优先次序**（第一个最该配）。"""

    subject: str = "不明确"
    intent: str = "其他"
    categories: tuple[str, ...] = ()
    reason: str = ""
    #: 模型 / 规则 —— 出问题时能看出这条是不是兜底来的
    source: str = "规则"
    #: 规则拿不准才值得问模型：同一句话每次配得不一样比配错更难受。
    needs_model: bool = False

    def to_dict(self) -> dict:
        return {"subject": self.subject, "intent": self.intent,
                "categories": list(self.categories), "reason": self.reason,
                "source": self.source}


def windows_for(script, units) -> list[CopyWindow]:
    """给每个配镜单元配前后各一句：用户点名的「你空腹的时候去」就落在区间外。"""
    captions = [caption for caption in getattr(script, "captions", ()) if caption.text]
    windows: list[CopyWindow] = []
    for unit in units:
        text = str(getattr(script, "text_between", lambda *_: "")(unit.start_frame,
                                                                  unit.end_frame) or "")
        before = _nearest(captions, unit.start_frame, direction=-1)
        after = _nearest(captions, unit.end_frame, direction=1)
        windows.append(CopyWindow(text=text, before=before, after=after,
                                  scene=unit.scene, strategy=unit.strategy))
    return windows


def _nearest(captions, frame: int, direction: int) -> str:
    if direction < 0:
        candidates = [item for item in captions if item.end_frame <= frame]
        return candidates[-1].text if candidates else ""
    candidates = [item for item in captions if item.start_frame >= frame]
    return candidates[0].text if candidates else ""


def read_by_rules(window: CopyWindow, project=None) -> CopyReading:
    """兜底/主判：关键词 + 项目分类。规则先判是故意的 —— 同一句话每次结果一样。"""
    text = _squash(window.text)
    if not text:
        # 这段没读到文案：不能把前后句的"老师/我"当成本段在说谁 ——
        # 曾把上一句「还有助教老师」当成本段主语，把最后一段纠成老师单人体式。
        return CopyReading(subject="不明确", intent="其他",
                           categories=categories_for("不明确", "其他", window, project),
                           reason="这段没读到文案，按原片画面兜底", source="规则")
    subject = _guess_subject(text, _squash(window.before))
    intent = _guess_intent(text)
    if intent == "老师资历" and subject != USER:
        subject = TEACHER
    categories = categories_for(subject, intent, window, project)
    reason = f"按文案关键词判断：说{subject}、在讲{intent}"
    # 规则拿不准才值得问模型；有原片思路可参考时，沿用原片思路就是合理答案。
    needs_model = (subject == "不明确" and intent == "其他" and not window.strategy)
    return CopyReading(subject=subject, intent=intent, categories=categories,
                       reason=reason, source="规则", needs_model=needs_model)


def normalize_reading(raw, window: CopyWindow, project=None) -> CopyReading:
    """把模型的回答洗净；缺失/离谱就退回规则。硬约束在这里兜住。"""
    fallback = read_by_rules(window, project)
    if not isinstance(raw, dict):
        return fallback
    subject = str(raw.get("subject", "")).strip()
    intent = str(raw.get("intent", "")).strip()
    subject = subject if subject in SUBJECTS else fallback.subject
    intent = intent if intent in INTENTS else fallback.intent
    # 模型容易把"报名/课程"当成报价：没有价格词就退回规则判的意图，不能据此纠成利益点。
    if intent == "价格课程" and not any(
            word in _squash(window.text) for word in _PRICE_WORDS):
        intent = fallback.intent if fallback.intent != "价格课程" else "其他"
    if intent == "老师资历" and subject != USER:
        subject = TEACHER
    text = _squash(window.text)
    categories = _known_categories(raw.get("categories"), project)
    categories = _guard_subject(subject, intent, categories, project)
    # 价格/优惠/报名课程不参与选类：模型就算推了「利益点」也不要，按原片大类重排。
    price_or_signup = intent == "价格课程" or (
        any(word in text for word in _SIGNUP_WORDS)
        and not any(word in text for word in _PRICE_WORDS))
    if price_or_signup:
        categories = categories_for(subject, intent, window, project)
    elif not categories:
        categories = categories_for(subject, intent, window, project)
    reason = str(raw.get("reason", "")).strip()[:200] or fallback.reason
    return CopyReading(subject=subject, intent=intent, categories=categories,
                       reason=reason, source="模型", needs_model=False)


def categories_for(subject: str, intent: str, window: CopyWindow, project=None) -> tuple[str, ...]:
    """按"说谁 + 说什么 + 原片思路"排分类优先级（只排库里真有的分类）。"""
    if project is None:
        return ()
    known = set(project.category_names)
    teacher = [name for name in project.category_names
               if project.is_teacher_category(name)]
    original = _original_category(window.strategy, project)
    out: list[str] = []

    if intent == "动作汇总":
        _append(out, _matching(project, GRID_WORDS))
    if subject == TEACHER and (intent in TEACHER_INTENTS or intent in TEACHER_GUIDE_INTENTS):
        _append(out, [original] if original in teacher else [])
        _append(out, teacher)
        if intent in TEACHER_GUIDE_INTENTS:
            # 说老师在跟练/教动作：老师画面优先，再补跟练/体式类；不能因为原片在户外就只留户外。
            _append(out, _matching(project, INTENT_KEYWORDS.get(intent, ())))
        return tuple(out[:3])
    if subject == "不明确" and intent == "动作教学":
        # 没说谁、但在教动作/讲体式：先素人类，再看老师/跟练类兜底。
        _append(out, _matching(project, ("素人体式",)))
        _append(out, _matching(project, INTENT_KEYWORDS["动作教学"]))
        if out:
            return tuple(out[:3])
    if subject == USER and intent in USER_INTENTS:
        _append(out, _matching(project, INTENT_KEYWORDS["跟练方式"]))
        return tuple(out[:3]) or tuple(teacher[:2])
    _append(out, _matching(project, INTENT_KEYWORDS.get(intent, ())))
    _append(out, [original] if original else [])
    if not out:
        # 新建分类可能没填画面思路；按分类名/说明跟这段文案的二字词重合度兜底。
        text = _squash(window.text)
        scored = sorted(((_overlap(text, item.name + item.note), item.name)
                         for item in project.categories), reverse=True)
        if scored and scored[0][0] > 0:
            _append(out, [scored[0][1]])
    return tuple(out[:3])


def _guess_subject(text: str, context: str) -> str:
    """先看这段自己在说谁；"我的学员"等归属先说学员，再按"我→老师"。"""
    if "学员" in text and any(word in text for word in ("我的", "一位", "这位")):
        return "学员/助教"
    # 2026-11-22 用户口径：文案里出现"助教老师"，一定配助教老师的空镜。
    # 先判助教，别被后面的"老师"抢走。
    if "助教" in text:
        return "学员/助教"
    if any(word in text for word in _TEACHER_WORDS) or "我" in text:
        return TEACHER
    if any(word in text for word in _STAFF_WORDS):
        return "学员/助教"
    if any(word in text for word in _USER_WORDS):
        return USER
    if any(word in context for word in _USER_WORDS):
        return USER
    # "在家 / 手机 / 回放 / 不用跑不用跳"说的是用户怎么练（用户 2026-11-26：
    # 「在家用一部手机就能学习了」必须配对着手机练习，不能因为上一句提到助教老师
    # 就把这段判成老师本人）。这段话自己说了"我/老师"的，上面已经判成老师了。
    if any(word in text for word in _FOLLOW_WORDS):
        return USER
    if any(word in context for word in _TEACHER_WORDS) or "我" in context:
        return TEACHER
    return "不明确"


def _guess_intent(text: str) -> str:
    """顺序有讲究：先判"是不是在列举/汇总"，再判利益点/痛点/跟练方式。"""
    if any(word in text for word in _SUMMARY_WORDS) and _has_body_word(text):
        return "动作汇总"
    if any(word in text for word in ("从事", "行业", "十多年", "十几年", "多年",
                                     "教龄", "从业", "经验")):
        return "老师资历"
    if any(word in text for word in _FOLLOW_WORDS):
        return "跟练方式"
    if any(word in text for word in _PRICE_WORDS):
        return "价格课程"
    if any(word in text for word in _EFFECT_WORDS):
        return "效果展示"
    if any(word in text for word in _PAIN_WORDS):
        return "痛点缓解"
    if "不用" not in text and any(word in text for word in _COMPARE_WORDS):
        return "对比"
    if any(word in text for word in _WITNESS_WORDS):
        return "学员见证"
    if any(word in text for word in _TEACH_WORDS):
        return "动作教学"
    if any(word in text for word in _SIGNUP_WORDS):
        return "其他"
    return "其他"


def _has_body_word(text: str) -> bool:
    """"很多""这些"要跟动作/体式一起出现才算汇总，不然"很多优惠"也会误判。"""
    return any(word in text for word in ("动作", "体式", "干货", "合集", "套", "姿势"))


def _matching(project, words: tuple[str, ...]) -> tuple[str, ...]:
    """分类名或说明里出现这些词的分类；**关键词顺序就是优先级**（用户定的顺序）。"""
    picked: list[str] = []
    for word in words:
        for category in project.categories:
            text = f"{category.name} {category.note}"
            if word in text and category.name not in picked:
                picked.append(category.name)
    return tuple(picked)


def _original_category(name: str, project) -> str:
    """原片这一镜标的就是分类名；不在配置里就当没有。"""
    return name if name and project.is_category(name) else ""


def _known_categories(raw, project) -> tuple[str, ...]:
    if project is None or not isinstance(raw, (list, tuple)):
        return ()
    known = set(project.category_names)
    kept: list[str] = []
    for item in raw:
        name = str(item).strip()
        if name in known and name not in kept:
            kept.append(name)
    return tuple(kept[:3])


def _guard_subject(subject: str, intent: str, categories: tuple[str, ...],
                   project) -> tuple[str, ...]:
    """说老师本人时，只留老师分类（动作汇总时额外允许多宫格）。

    模型很容易被"老师带学员"和"助教老师"同属一个 strategy 带偏，
    这条硬约束就是 sample_v09 那次「配个助教带练」的护栏。
    """
    if project is None or subject != TEACHER or intent not in TEACHER_INTENTS:
        return categories
    teacher = {category.name for category in project.categories
               if project.is_teacher_category(category.name)}
    allowed = set(_matching(project, GRID_WORDS))
    kept = [name for name in categories if name in teacher or name in allowed]
    return tuple(kept)


def _append(out: list[str], names) -> None:
    for name in names:
        if name and name not in out:
            out.append(name)


def _overlap(text: str, other: str) -> int:
    left = {text[index:index + 2] for index in range(len(text) - 1)}
    right = {other[index:index + 2] for index in range(len(other) - 1)}
    return len(left & right)


def _squash(text: str) -> str:
    return "".join(str(text or "").split())

#: 文案纠错白名单（原片大类为准，只有明确冲突才改；其余一律沿用原片大类）。
def correction_of(reading, source_category: str, project) -> tuple[str, str]:
    """原片大类与文案明显冲突时，给出该换到哪个大类。

    按顺序处理：说助教/学员而原片是老师类；列举动作而原片是单条演示；
    讲效果而原片不是利益点类；原片只是户外场地而文案在讲别的。
    报价/优惠不参与纠错；其余沿用原片大类。返回 (目标大类, 人话理由)，不改返回 ("", "")。
    """
    if reading is None or project is None or not source_category:
        return ("", "")
    if not project.is_category(source_category):
        return ("", "")
    if reading.subject == "学员/助教" and project.is_teacher_category(source_category):
        target = _first_category(project, _STAFF_WORDS, plain=True)
        if target and target != source_category:
            return (target, "文案明显在说助教/学员，原片却是老师类")
        return ("", "")
    if reading.intent == "动作汇总":
        target = _first_category(project, GRID_WORDS)
        if target and target != source_category:
            return (target, "文案在列举多个动作/体式，原片只有一条演示")
        return ("", "")
    phone = _follow_correction(reading, source_category, project)
    if phone:
        return (phone, f"文案在说学员在家对着手机跟练，原片却是「{source_category}」")
    teacher = _teacher_correction(reading, source_category, project)
    if teacher:
        return (teacher, f"文案在说老师本人，原片却是「{source_category}」")
    effect = _effect_correction(reading, source_category, project)
    if effect:
        return (effect, f"文案在讲身材变化/效果，原片却是「{source_category}」")
    outdoor = _outdoor_correction(reading, source_category, project)
    if outdoor:
        return (outdoor, f"原片只是户外场地，文案在讲{reading.intent}，改按文案配")
    return ("", "")
