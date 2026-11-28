"""文案理解：说谁 / 说什么 / 推荐哪类画面。

守的是用户 2026-10-22 点名的三句（sample_v09 实测配错的）：
  · 「从事普拉提行业，已经十多年了」→ 说示例老师甲本人，不能配助教；
  · 「你空腹的时候去 + 练习美体普拉提」→ 说用户，配素人 / 对着手机练习；
  · 「总结出了很多实用的有效动作」→ 在列举动作，多宫格排第一。
"""

from server.domain.video.copy_reading import (
    CopyReading,
    CopyWindow,
    categories_for,
    correction_of,
    normalize_reading,
    read_by_rules,
    windows_for,
)
from server.domain.video.project import Category, Project
from server.domain.video.script import Caption, VideoScript
from server.domain.video.style import StyleUnit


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
            ("跑步 跳广场舞", "户外运动"),
        )),
    )


def unit(text: str = "", scene: str = "", strategy: str = "示例老师甲老师单人体式") -> StyleUnit:
    return StyleUnit(text=text, scene=scene, strategy=strategy, frames=90, start_frame=620)


class TestWindowContext:
    def test_带上前后各一句(self):
        script = VideoScript(asset_id="v", captions=(
            Caption(0, 100, "你空腹的时候去"),
            Caption(100, 200, "练习美体普拉提"),
            Caption(200, 300, "就算只是运动20分钟"),
        ))
        single = StyleUnit(scene="演示动作", strategy="示例老师甲老师单人体式",
                           frames=90, start_frame=100)
        windows = windows_for(script, [single])

        assert windows[0].text == "练习美体普拉提"
        assert windows[0].before == "你空腹的时候去"
        assert windows[0].after == "就算只是运动20分钟"

    def test_前一句在区间外也要拿到(self):
        script = VideoScript(asset_id="v", captions=(
            Caption(0, 620, "你空腹的时候去"),
            Caption(620, 700, "练习美体普拉提"),
        ))
        windows = windows_for(script, [unit()])

        assert windows[0].before == "你空腹的时候去"
        assert windows[0].text == "练习美体普拉提"


class TestRules:
    def test_老师资历说的是老师本人_分类不含助教(self):
        window = CopyWindow(text="从事普拉提行业，已经十多年了",
                            scene="一名教练带领几位学员做动作", strategy="示例老师甲老师带学员练习")

        reading = read_by_rules(window, project())

        assert reading.subject == "老师本人"
        assert reading.intent == "老师资历"
        assert "助教老师" not in reading.categories
        assert set(reading.categories) <= {"示例老师甲老师单人体式", "示例老师甲老师带学员练习"}

    def test_用户视角带前文_配素人或手机跟练(self):
        window = CopyWindow(text="练习美体普拉提", before="你空腹的时候去",
                            scene="穿着运动装的人在演示动作", strategy="示例老师甲老师单人体式")

        reading = read_by_rules(window, project())

        assert reading.subject == "用户"
        assert reading.categories[0] == "对着手机练习"

    def test_列举动作_多宫格排第一(self):
        window = CopyWindow(text="总结出了很多实用的，有效动作",
                            scene="穿红色上衣的男子演示动作", strategy="示例老师甲老师单人体式")

        reading = read_by_rules(window, project())

        assert reading.intent == "动作汇总"
        assert reading.categories[0] == "多宫格空镜"
        assert "示例老师甲老师单人体式" in reading.categories

    def test_说用户时不会硬凑老师分类(self):
        window = CopyWindow(text="你空腹的时候去练", strategy="示例老师甲老师单人体式")

        categories = categories_for("用户", "跟练方式", window, project())

        assert categories[0] == "对着手机练习"
        assert "示例老师甲老师单人体式" not in categories

    def test_只是陈述时长_不硬拗成跟练方式(self):
        window = CopyWindow(text="就算只是运动20分钟", strategy="示例老师甲老师单人体式")

        reading = read_by_rules(window, project())

        assert reading.intent == "其他"
        assert reading.categories == ("示例老师甲老师单人体式",)
        assert reading.needs_model is False

    def test_对比跑步_只理解不硬改原片思路(self):
        window = CopyWindow(text="也比你跑步跳操还有用", strategy="示例老师甲老师单人体式")

        reading = read_by_rules(window, project())

        assert reading.intent == "对比"
        # 对比只是"理解"：不强行换成跑步画面，原片思路（老师示范）还排第一
        assert reading.categories == ("示例老师甲老师单人体式",)

    def test_下一句的你我不能带偏这一句的说话人(self):
        window = CopyWindow(text="练习美体普拉提", after="大家跟着我一起练",
                            strategy="示例老师甲老师单人体式")

        reading = read_by_rules(window, project())

        assert reading.subject == "不明确"

    def test_空文案不借用前后句的主语(self):
        """2026-11-26：上一句「还有助教老师」不能当成本段主语，把空段纠成老师类。"""
        window = CopyWindow(text="", before="还有助教老师", after="错过了这次",
                            strategy="对着手机练习")

        reading = read_by_rules(window, project())

        assert reading.subject == "不明确"
        assert reading.categories == ("对着手机练习",)
        assert correction_of(reading, "对着手机练习", project()) == ("", "")

    def test_在家用手机学习_判用户_配对着手机练习(self):
        """用户 2026-11-26 验收：「在家用一部手机就能学习了」要配对着手机练习。"""
        window = CopyWindow(text="在家用一部手机就能学习了", before="还有助教老师")

        reading = read_by_rules(window, project())

        assert reading.subject == "用户"
        assert reading.intent == "跟练方式"
        assert reading.categories[0] == "对着手机练习"
        assert correction_of(reading, "示例老师甲老师带学员练习", project()) == ("", "")

    def test_只有规则完全没线索才需要问模型(self):
        no_hint = CopyWindow(text="嗯", strategy="")
        with_hint = CopyWindow(text="嗯", strategy="示例老师甲老师单人体式")

        assert read_by_rules(no_hint, project()).needs_model is True
        assert read_by_rules(with_hint, project()).needs_model is False


class TestNormalize:
    def test_模型给老师本人配助教_硬约束会挡掉(self):
        window = CopyWindow(text="从事普拉提行业，已经十多年了", strategy="示例老师甲老师带学员练习")
        raw = {"subject": "老师本人", "intent": "老师资历",
               "categories": ["助教老师"], "reason": "模型看错了"}

        reading = normalize_reading(raw, window, project())

        assert "助教老师" not in reading.categories
        assert set(reading.categories) <= {"示例老师甲老师单人体式", "示例老师甲老师带学员练习"}
        assert reading.source == "模型"

    def test_模型乱给字段_退回规则(self):
        window = CopyWindow(text="总结出了很多实用的，有效动作", strategy="示例老师甲老师单人体式")

        reading = normalize_reading({"subject": "外星人", "intent": "看不懂"}, window, project())

        assert reading.subject in ("不明确", "老师本人")
        assert reading.intent == "动作汇总"
        assert reading.categories[0] == "多宫格空镜"

    def test_模型没回答就走规则兜底(self):
        window = CopyWindow(text="身材更是紧致了", strategy="利益点")

        reading = normalize_reading(None, window, project())

        assert reading.source == "规则"
        assert reading.intent == "效果展示"
        assert reading.categories[0] == "利益点"


def outdoor_project() -> Project:
    """真实分类名：户外场地做普拉提被误标「户外运动」那两条片子的项目形状。"""
    return Project(
        id="普拉提", teacher="示例老师甲", teachers=("示例老师甲",), keywords=("普拉提",),
        teacher_categories=("示例老师甲老师单人体式", "示例老师甲老师带学员练习"),
        categories=tuple(Category(name, note) for name, note in (
            ("示例老师甲老师单人体式", "示例老师甲本人在演示动作"),
            ("示例老师甲老师带学员练习", "示例老师甲带学员一起练"),
            ("对着手机练习", "在家对着手机或支架跟练"),
            ("素人体式", "普通学员/素人在做动作"),
            ("利益点", "展示身材变化、体态"),
            ("痛点", "展示哪里痛、哪里不舒服"),
            ("多宫格空镜", "多宫格、分屏排版展示多个动作"),
            ("户外运动", "户外跑步、跳广场舞"),
        )),
    )


class Test户外场地误判纠错:
    """2026-11-20 用户验收：户外场地做普拉提，原片被标户外运动，候选池只剩跑步。"""

    def test_老师跟练_先配老师类不配户外(self):
        window = CopyWindow(text="跟着我练习，中老年美体普拉提吧", strategy="户外运动")

        reading = read_by_rules(window, outdoor_project())
        target, _reason = correction_of(reading, "户外运动", outdoor_project())

        assert reading.subject == "老师本人"
        assert reading.intent == "跟练方式"
        assert reading.categories[0] == "示例老师甲老师单人体式"
        assert target == "示例老师甲老师单人体式"
        assert target != "户外运动"

    def test_讲身材变化_纠到利益点(self):
        window = CopyWindow(text="中老年美体普拉提吧，等看到身材惊讶的变化",
                            strategy="户外运动")

        reading = read_by_rules(window, outdoor_project())
        target, _reason = correction_of(reading, "户外运动", outdoor_project())

        assert reading.intent == "效果展示"
        assert target == "利益点"

    def test_对着手机练习但文案讲效果_纠到利益点(self):
        window = CopyWindow(text="现在的身材变化，惊艳了所有人", strategy="对着手机练习")

        reading = read_by_rules(window, outdoor_project())
        target, _reason = correction_of(reading, "对着手机练习", outdoor_project())

        assert reading.intent == "效果展示"
        assert target == "利益点"

    def test_动作轻柔简单_纠到素人体式不是户外(self):
        window = CopyWindow(text="动作极简单，动作轻柔简单，练的时候呢",
                            strategy="户外运动")

        reading = read_by_rules(window, outdoor_project())
        target, _reason = correction_of(reading, "户外运动", outdoor_project())

        assert reading.intent == "动作教学"
        assert reading.categories[0] == "素人体式"
        assert target == "素人体式"
        assert target != "户外运动"

    def test_真户外跑步文案_不纠错(self):
        project_row = outdoor_project()
        for text in ("每天跑几公里都不掉秤", "每天跑几公里"):
            window = CopyWindow(text=text, strategy="户外运动")
            reading = read_by_rules(window, project_row)

            assert correction_of(reading, "户外运动", project_row) == ("", "")

    def test_老师主体_原片是素人_纠到老师类(self):
        """重跑实测：原片素人、文案说老师本人，不能继续配素人。"""
        window = CopyWindow(text="跟着我练习，中老年美体普拉提吧", strategy="素人体式")

        reading = read_by_rules(window, outdoor_project())
        target, reason = correction_of(reading, "素人体式", outdoor_project())

        assert reading.subject == "老师本人"
        assert target == "示例老师甲老师单人体式"
        assert "老师本人" in reason

    def test_老师主体_动作教学_纠到第一个老师类(self):
        from server.domain.video.copy_reading import CopyReading

        reading = CopyReading(subject="老师本人", intent="动作教学",
                              categories=("示例老师甲老师带学员练习", "素人体式"))
        target, _reason = correction_of(reading, "素人体式", outdoor_project())

        assert target == "示例老师甲老师带学员练习"


class Test动作教学分类:
    def test_老师说话时先放老师类_再放跟练类(self):
        window = CopyWindow(text="跟着我练习", strategy="户外运动")

        categories = categories_for("老师本人", "跟练方式", window, outdoor_project())

        assert categories[0] == "示例老师甲老师单人体式"
        assert "户外运动" not in categories

    def test_没说谁在教动作_先放素人体式(self):
        window = CopyWindow(text="动作简单轻柔", strategy="户外运动")

        categories = categories_for("不明确", "动作教学", window, outdoor_project())

        assert categories[0] == "素人体式"
        assert "户外运动" not in categories


class Test效果展示优先利益点:
    """2026-11-20 用户验收：效果展示时即使原片大类也在候选里，也要纠到利益点。"""

    def test_source痛点也在候选里_照样纠到利益点(self):
        window = CopyWindow(text="手臂粗，妈妈臀给解决了，现在的身材变化，惊艳了所有人",
                            strategy="痛点")

        reading = read_by_rules(window, outdoor_project())
        target, _reason = correction_of(reading, "痛点", outdoor_project())

        assert reading.intent == "效果展示"
        assert "痛点" in reading.categories, "真实数据里 source 就在 categories 里"
        assert target == "利益点"

    def test_source已是利益点子类_不改(self):
        project = Project(id="普拉提", categories=(
            Category("利益点", "展示身材变化", children=(Category("腰腹"),)),
            Category("痛点", "展示哪里痛")))
        reading = CopyReading(intent="效果展示", categories=("利益点",))

        assert correction_of(reading, "利益点/腰腹", project) == ("", "")

    def test_source痛点但讲的是痛点缓解_不改(self):
        reading = CopyReading(intent="痛点缓解", categories=("利益点", "痛点"))

        assert correction_of(reading, "痛点", outdoor_project()) == ("", "")


class Test学员归属:
    """2026-11-20 用户验收：句子里有"我"不等于说老师本人，明确"我的学员"要先判学员。"""

    def test_我的一位学员_不判老师本人(self):
        window = CopyWindow(text="这是我一位48的学员陈姐，她每天坚持在家",
                            strategy="对着手机练习")

        reading = read_by_rules(window, outdoor_project())

        assert reading.subject == "学员/助教"
        assert reading.categories[0] in ("对着手机练习", "素人体式")
        assert correction_of(reading, "对着手机练习", outdoor_project()) == ("", "")

    def test_老师资历句不被归属规则误伤(self):
        window = CopyWindow(text="我从事普拉提十多年，教过的学员很多")

        reading = read_by_rules(window, outdoor_project())

        assert reading.subject == "老师本人"
        assert reading.intent == "老师资历"

    def test_我带学员一起练_仍判老师本人(self):
        window = CopyWindow(text="我带学员一起练", strategy="示例老师甲老师带学员练习")

        reading = read_by_rules(window, outdoor_project())

        assert reading.subject == "老师本人"


class Test助教老师:
    """2026-11-22 用户口径：文案里出现"助教老师"，一定是给助教老师的空镜。"""

    def test_文案出现助教老师_配助教老师的空镜(self):
        window = CopyWindow(text="我们的助教老师每天带大家练", strategy="示例老师甲老师单人体式")

        reading = read_by_rules(window, project())
        target, _reason = correction_of(reading, "示例老师甲老师单人体式", project())

        assert reading.subject == "学员/助教"
        assert target == "助教老师"

    def test_我的学员里没有助教字样_仍按学员走(self):
        window = CopyWindow(text="这是我一位48的学员陈姐，她每天坚持在家",
                            strategy="对着手机练习")

        reading = read_by_rules(window, project())

        assert reading.subject == "学员/助教"
        assert "助教老师" not in reading.categories
