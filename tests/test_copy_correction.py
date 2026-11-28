"""文案纠错白名单：原片大类为准，只有三种明确冲突才换大类。

这是用户口径②（原片硬、文案只纠错）的落地清单，守住"不乱换"。
"""

from server.domain.video.copy_correction import blocked_categories
from server.domain.video.copy_reading import (
    CopyReading, CopyWindow, correction_of, normalize_reading, read_by_rules,
)
from server.domain.video.project import Category, Project


def project() -> Project:
    return Project(
        id="普拉提", teacher="示例老师甲", teachers=("示例老师甲",), keywords=("普拉提",),
        teacher_categories=("示例老师甲老师单人体式", "示例老师甲老师带学员练习"),
        categories=tuple(Category(name, note) for name, note in (
            ("示例老师甲老师单人体式", "示例老师甲本人在演示"),
            ("示例老师甲老师带学员练习", "示例老师甲带学员"),
            ("助教老师", "助教带练"),
            ("素人体式", "普通学员"),
            ("对着手机练习", "在家对手机练"),
            ("利益点", "身材变化"),
            ("痛点", "久坐酸痛"),
            ("多宫格空镜", "多宫格拼接"),
        )),
    )


def reading(subject: str = "不明确", intent: str = "其他") -> CopyReading:
    return CopyReading(subject=subject, intent=intent)


def test_说助教而原片是老师_换到助教():
    target, reason = correction_of(reading("学员/助教", "学员见证"),
                                   "示例老师甲老师单人体式", project())
    assert target == "助教老师"
    assert reason


def test_说助教但原片本来就不是老师_不换():
    assert correction_of(reading("学员/助教", "学员见证"), "素人体式", project()) == ("", "")


def test_列举动作_换到多宫格():
    target, _ = correction_of(reading("老师本人", "动作汇总"),
                              "示例老师甲老师单人体式", project())
    assert target == "多宫格空镜"


def test_已经是多宫格_不换():
    assert correction_of(reading("老师本人", "动作汇总"), "多宫格空镜", project()) == ("", "")


def test_报价_也不再换利益点():
    """用户 2026-11-09 定：价格/优惠和利益点脱钩，按原片画面走。"""
    assert correction_of(reading("课程/价格", "价格课程"), "素人体式", project()) == ("", "")


def test_原片是老师类动作_报价也不换():
    assert correction_of(reading("课程/价格", "价格课程"),
                         "示例老师甲老师单人体式", project()) == ("", "")


def test_旧词表分类_一律不纠错():
    assert correction_of(reading("学员/助教", "学员见证"),
                         "老师本人示范", project()) == ("", "")


def test_没有原片分类或没有项目_不纠错():
    assert correction_of(reading("学员/助教", "学员见证"), "", project()) == ("", "")
    assert correction_of(reading("学员/助教", "学员见证"), "素人体式", None) == ("", "")
    assert correction_of(None, "素人体式", project()) == ("", "")


def test_普通文案不纠错():
    assert correction_of(reading("用户", "跟练方式"), "素人体式", project()) == ("", "")


def test_报名课程只是行动号召_不当报价_不换利益点():
    """真实案例：先把这个课程，先报名了 —— 原片是动作类，不能因为“报名/课程”纠成利益点。"""
    got = read_by_rules(CopyWindow(text="先把这个课程，先报名了"), project())

    assert got.intent != "价格课程"
    assert correction_of(got, "素人体式", project()) == ("", "")


def test_真报价也不换利益点():
    got = read_by_rules(CopyWindow(text="今天报名只要 99 元"), project())

    assert got.intent == "价格课程"
    assert correction_of(got, "素人体式", project()) == ("", "")


def test_模型把报名课程说成报价_也要拦回来():
    got = normalize_reading(
        {"subject": "课程/价格", "intent": "价格课程"},
        CopyWindow(text="先把这个课程，先报名了"), project(),
    )

    assert got.intent != "价格课程"
    assert correction_of(got, "素人体式", project()) == ("", "")


def test_价格和报名_模型推利益点也不要_按原片分类来():
    price = normalize_reading(
        {"subject": "课程/价格", "intent": "价格课程", "categories": ["利益点"]},
        CopyWindow(text="今天报名有优惠", strategy="素人体式"), project(),
    )
    signup = normalize_reading(
        {"subject": "课程/价格", "intent": "其他", "categories": ["利益点"]},
        CopyWindow(text="先把这个课程，先报名了", strategy="素人体式"), project(),
    )

    assert "利益点" not in price.categories
    assert "素人体式" in price.categories
    assert "利益点" not in signup.categories
    assert "素人体式" in signup.categories


class TestEffectBlocksTeacher:
    """2026-11-26 用户验收：「体态轻盈，浑身充满活力」配成了老师带学员的空镜。"""

    def test_讲效果时挡掉老师出镜类(self):
        got = blocked_categories(reading("不明确", "效果展示"), "体态轻盈，浑身充满活力",
                                 project())

        assert got == {"示例老师甲老师单人体式", "示例老师甲老师带学员练习", "助教老师"}

    def test_文案自己点名老师_不挡(self):
        assert blocked_categories(reading("不明确", "效果展示"),
                                  "老师这个体态真轻盈", project()) == set()

    def test_说老师本人的段_不挡(self):
        assert blocked_categories(reading("老师本人", "效果展示"),
                                  "体态轻盈", project()) == set()

    def test_不是讲效果的段_不挡(self):
        assert blocked_categories(reading("不明确", "动作教学"),
                                  "这个动作简单", project()) == set()
