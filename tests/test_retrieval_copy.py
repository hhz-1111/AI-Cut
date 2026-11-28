"""文案理解接进预筛/配镜：分类优先级、"说老师就不能配助教"、多宫格保底进候选。"""

from server.domain.video.copy_reading import CopyReading
from server.domain.video.match import Pick
from server.domain.video.matching import match_film as _match_film
from server.domain.video.materials import MaterialProfile
from server.domain.video.plan import PlanSegment
from server.domain.video.project import Category, Project
from server.domain.video.retrieval import PrefilterConfig, prefilter as _prefilter
from server.domain.video.script import Caption, VideoScript
from server.domain.video.style import StyleProfile, StyleUnit

#: 这个文件守的是"文案只纠错、原片大类是硬边界"的 2026-11-08 口径。
#: 3.4 之后默认值改成 soft 了，所以显式传 hard —— 测老契约，别跟着默认值漂。
HARD = PrefilterConfig(scope_mode="hard")


def prefilter(*args, **kwargs):
    kwargs.setdefault("config", HARD)
    return _prefilter(*args, **kwargs)


def match_film(*args, **kwargs):
    kwargs.setdefault("config", HARD)
    return _match_film(*args, **kwargs)

PROJECT = Project(
    id="普拉提", teacher="示例老师甲", teachers=("示例老师甲",), keywords=("普拉提",),
    teacher_categories=("示例老师甲老师动作", "示例老师甲老师带学员练习"),
    categories=tuple(Category(name, note) for name, note in (
        ("示例老师甲老师动作", "示例老师甲本人在演示"),
        ("示例老师甲老师带学员练习", "示例老师甲带学员"),
        ("助教老师", "助教带练"),
        ("素人体式", "普通学员"),
        ("对着手机练习", "在家对手机练"),
        ("利益点", "身材变化"),
        ("痛点", "久坐酸痛"),
        ("多宫格空镜", "多宫格体式"),
    )),
)


def profile(asset_id: str, group: str, summary: str = "",
            intents=()) -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4", project="普拉提",
                           group=group, summary=summary,
                           intents=tuple(intents), content_hash=asset_id, frames=120)


def all_profiles() -> list[MaterialProfile]:
    return [
        profile("teacher1", "示例老师甲老师动作", "示例老师甲在瑜伽垫上演示动作",
                ("动作教学", "老师资历")),
        profile("teacher2", "示例老师甲老师带学员练习", "示例老师甲带一名学员一起练",
                ("带学员", "动作教学")),
        profile("assistant", "助教老师", "助教老师手把手指导学员",
                ("助教", "学员指导")),
        profile("grid", "多宫格空镜", "一位男士各种健身动作的多宫格拼接",
                ("动作教学", "体式展示")),
        profile("phone", "对着手机练习", "在家对着手机支架练",
                ("跟练方便", "居家练习")),
        profile("plain", "素人体式", "素人学员在练动作", ("学员练习",)),
    ]


def unit(strategy: str = "示例老师甲老师动作", scene: str = "穿运动装的人演示动作") -> StyleUnit:
    return StyleUnit(text="", scene=scene, strategy=strategy, frames=90, start_frame=0)


def style_of(*strategies: str) -> StyleProfile:
    return StyleProfile.from_units("v01", [StyleUnit(strategy=item) for item in strategies])


def reading(subject: str, intent: str, categories: tuple[str, ...]) -> CopyReading:
    return CopyReading(subject=subject, intent=intent, categories=categories,
                       reason="测试", source="模型")


class TestPrefilterWithReading:
    def test_说老师本人_候选里不能有助教(self):
        got = prefilter(unit("示例老师甲老师带学员练习"), "从事普拉提行业，已经十多年了",
                        all_profiles(), style_of("示例老师甲老师带学员练习"), PROJECT,
                        reading=reading("老师本人", "老师资历",
                                        ("示例老师甲老师带学员练习", "示例老师甲老师动作")))

        groups = [item.group for item in got.candidates]
        assert "助教老师" not in groups
        assert "示例老师甲老师带学员练习" in groups
        assert got.mode.startswith("按原片")

    def test_动作汇总_多宫格排候选第一(self):
        got = prefilter(unit("示例老师甲老师动作"), "总结出了很多实用的，有效动作",
                        all_profiles(), style_of("示例老师甲老师动作"), PROJECT,
                        reading=reading("不明确", "动作汇总",
                                        ("多宫格空镜", "示例老师甲老师动作")))

        assert got.candidates[0].group == "多宫格空镜"

    def test_用户视角也不换大类_原片大类优先(self):
        # 2026-11-08 口径：文案只纠错，"说用户"不在三种纠错白名单里 → 不换大类
        got = prefilter(unit("示例老师甲老师动作"), "你空腹的时候去，练习美体普拉提",
                        all_profiles(), style_of("示例老师甲老师动作"), PROJECT,
                        reading=reading("用户", "跟练方式",
                                        ("对着手机练习", "素人动作")))

        assert all(item.group == "示例老师甲老师动作" for item in got.candidates)
        assert got.mode == "按原片思路"

    def test_没有文案理解时保持老行为(self):
        got = prefilter(unit("示例老师甲老师动作"), "随便说点什么",
                        all_profiles(), style_of("示例老师甲老师动作"), PROJECT)

        assert got.mode == "按原片思路"
        assert all(item.group in ("示例老师甲老师动作",) for item in got.candidates)


def capturing_chooser(seen: dict):
    def choose(script_text, candidates, wanted, used, hint=""):
        seen["candidates"] = list(candidates)
        seen["hint"] = hint
        return [Pick(asset_id=candidates[0].asset_id, why="按文案理解挑的")]

    return choose


class TestMatchFilmWithReading:
    def test_配镜时把文案理解传给模型_并挡掉助教(self):
        seen: dict = {}
        script = VideoScript(asset_id="v", captions=(Caption(0, 90, "从事普拉提行业，已经十多年了"),))

        got = match_film("v01", [unit("示例老师甲老师带学员练习")], script, all_profiles(),
                         capturing_chooser(seen), PROJECT, style_of("示例老师甲老师带学员练习"),
                         readings=[reading("老师本人", "老师资历",
                                           ("示例老师甲老师带学员练习", "示例老师甲老师动作"))])

        groups = [item.group for item in seen["candidates"]]
        assert "助教老师" not in groups
        assert "说的是「老师本人」" in seen["hint"]
        assert "多宫格" in seen["hint"]
        assert got.matches[0].pieces[0].asset_id in {"teacher1", "teacher2"}


class TestPlanReading:
    def test_分镜段里带文案理解和挑选理由(self):
        segment = PlanSegment(start_frame=0, end_frame=90, script_text="文案",
                              reading={"subject": "老师本人", "intent": "老师资历"},
                              picks=({"asset_id": "a", "why": "说的是老师本人"},))

        row = segment.to_dict(30.0)

        assert row["reading"]["subject"] == "老师本人"
        assert row["picks"][0]["why"] == "说的是老师本人"
