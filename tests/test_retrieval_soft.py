"""配镜 3.4 软边界：意图定类 + 画面描述检索（分类只加分），以及 soft/hard 一键切回。

守的四条（都能单独跑，不调模型）：
  · 默认 soft；hard 开关能原样回到"原片大类硬边界"；
  · 意图层优先级：文案纠错 → 文案倾向分类 → 原片大类兜底；
  · 画面描述是主排序（分类命中只加分，跨大类也能排第一）；
  · 软边界也保留"跑步类专用画面"这条安全阀。
"""

import pytest

from server.domain.video.copy_reading import CopyReading
from server.domain.video.match import MATCH_RULE_VERSION, guide_for
from server.domain.video.materials import MaterialProfile
from server.domain.video.project import Category, Project
from server.domain.video.retrieval import PrefilterConfig, prefilter
from server.domain.video.retrieval_soft import (
    intent_targets,
    scene_description_score,
)
from server.domain.video.retrieval_text import text_overlap
from server.domain.video.style import StyleProfile, StyleUnit
from server.infra.config_defaults import DEFAULT_MATCH, prefilter_config_of

PROJECT = Project(
    id="普拉提", teacher="示例老师甲", teachers=("示例老师甲",),
    teacher_categories=("示例老师甲老师单人体式",),
    categories=(Category("示例老师甲老师单人体式", "老师一个人演示动作"),
                Category("对着手机练习", "在家对着手机/支架跟练"),
                Category("利益点", "展示身材变化、体态",
                         children=(Category("腰腹"), Category("全身"))),
                Category("户外运动", "户外跑步、跳广场舞"),
                Category("痛点", "久坐酸痛")))


def profile(asset_id: str, group: str, summary: str = "") -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project="普拉提", group=group, summary=summary,
                           content_hash=asset_id, frames=90)


def unit(strategy: str = "", scene: str = "") -> StyleUnit:
    return StyleUnit(scene=scene, strategy=strategy, frames=90, start_frame=0)


def style_of(*strategies: str) -> StyleProfile:
    return StyleProfile.from_units("v", [StyleUnit(strategy=item) for item in strategies])


class TestDefaultAndSwitch:
    def test_默认是软边界(self):
        assert PrefilterConfig().scope_mode == "soft"
        assert DEFAULT_MATCH["scope_mode"] == "soft"

    def test_hard开关原样回到原片大类硬边界(self):
        candidates = [profile("phone", "对着手机练习", "在家对着手机跟练"),
                      profile("benefit", "利益点", "对镜展示身材")]
        got = prefilter(unit("对着手机练习", "在家拿一部手机跟着练"), "跟着练", candidates,
                        style_of("对着手机练习"), PROJECT,
                        PrefilterConfig(scope_mode="hard"))

        assert [item.asset_id for item in got.candidates] == ["phone"]
        assert got.mode == "按原片思路"

    def test_soft不硬砍候选池_跨大类也能进候选(self):
        candidates = [profile("phone", "对着手机练习", "在家对着手机跟练"),
                      profile("benefit", "利益点", "对镜展示身材")]
        got = prefilter(unit("对着手机练习", "在家拿一部手机跟着练"), "跟着练", candidates,
                        style_of("对着手机练习"), PROJECT)

        assert {item.group for item in got.candidates} == {"对着手机练习", "利益点"}
        assert got.mode.startswith("软边界")

    def test_写错的scope_mode直接报错(self):
        with pytest.raises(ValueError):
            prefilter(unit("利益点"), "文案", [profile("a", "利益点")],
                      style_of("利益点"), PROJECT, PrefilterConfig(scope_mode="半软"))

    def test_跨片用过的素材优先避开(self):
        candidates = [profile("a", "利益点"), profile("b", "利益点"),
                      profile("c", "利益点"), profile("d", "利益点")]

        got = prefilter(unit("利益点", "展示身材"), "文案", candidates,
                        style_of("利益点"), PROJECT, avoid={"a"})

        assert [item.asset_id for item in got.candidates] == ["b", "c", "d"]

    def test_避完不够候选池就放开复用(self):
        candidates = [profile("a", "利益点"), profile("b", "利益点")]

        got = prefilter(unit("利益点", "展示身材"), "文案", candidates,
                        style_of("利益点"), PROJECT, avoid={"a", "b"})

        assert {item.asset_id for item in got.candidates} == {"a", "b"}
        assert "放开跨片复用" in got.mode

    def test_目标分类被别的片子用光_只放开这一类(self):
        """2026-11-26 用户验收：在家手机跟练的文案，不能因为手机素材都被用过就配素人。"""
        candidates = [profile("phone1", "对着手机练习", "在家对着手机跟练"),
                      profile("phone2", "对着手机练习", "客厅手机支架跟练"),
                      profile("a", "素人体式"), profile("b", "素人体式"),
                      profile("c", "素人体式")]
        reading = CopyReading(intent="跟练方式", categories=("对着手机练习",))

        got = prefilter(unit("对着手机练习", "对着手机支架练"),
                        "在家用一部手机就能学习了", candidates,
                        style_of("对着手机练习"), PROJECT, avoid={"phone1", "phone2"},
                        reading=reading)

        assert {"phone1", "phone2"} <= {item.asset_id for item in got.candidates}
        assert "放开跨片复用" in got.mode


class TestIntentLayer:
    def test_意图层优先级_纠错大于倾向分类大于原片兜底(self):
        scope = PROJECT.category_scope("对着手机练习")

        targets, source = intent_targets(None, ("", ""), scope, PROJECT)
        assert targets == scope and source == "原片兜底"

        targets, source = intent_targets(None, ("利益点", "文案在讲效果"), scope, PROJECT)
        assert targets == PROJECT.category_scope("利益点") and source == "文案纠错"

        reading = CopyReading(intent="其他", categories=("利益点",))
        targets, source = intent_targets(reading, ("", ""), scope, PROJECT)
        assert targets == PROJECT.category_scope("利益点") and source == "文案意图"

    def test_没登记的分类不算意图_退回原片兜底(self):
        scope = PROJECT.category_scope("对着手机练习")
        reading = CopyReading(intent="其他", categories=("这分类不存在",))
        targets, source = intent_targets(reading, ("", ""), scope, PROJECT)

        assert targets == scope and source == "原片兜底"

    def test_原片分类和文案意图都没有_就全库按画面挑(self):
        got = prefilter(unit("", "对镜展示身材"), "练完身材更好",
                        [profile("a", "利益点", "对镜展示身材")],
                        style_of("利益点"), PROJECT)

        assert got.candidates
        assert "文案兜底" in got.mode

    def test_文案意图能让跨大类素材排第一(self):
        got = prefilter(unit("对着手机练习", "在家对着手机跟练"),
                        "现在的身材变化，惊艳了所有人",
                        [profile("phone", "对着手机练习", "在家对着手机跟练"),
                         profile("benefit", "利益点", "对镜展示身材变化")],
                        style_of("对着手机练习"), PROJECT,
                        reading=CopyReading(intent="效果展示", categories=("利益点",)))

        assert got.candidates[0].group == "利益点"
        assert "软边界" in got.mode


class TestSceneDescription:
    def test_画面描述能压过分类加分_跨大类排第一(self):
        candidates = [
            profile("benefit", "利益点", "对镜展示身材曲线"),
            profile("phone", "对着手机练习",
                    "一位女士在客厅的瑜伽垫上对着手机镜头做拉伸动作"),
        ]
        got = prefilter(unit("利益点", "一位女士在客厅的瑜伽垫上对着手机镜头做拉伸动作"),
                        "练完身材更好", candidates, style_of("利益点"), PROJECT,
                        reading=CopyReading(intent="其他", categories=("利益点",)))

        assert got.candidates[0].asset_id == "phone"
        assert got.ranked[0].scene_score > got.ranked[1].scene_score

    def test_画面分用覆盖率_不会被长描述稀释成零(self):
        long_text = "在家里的客厅跟着支架上的手机一起做动作，" * 4
        row = profile("phone", "对着手机练习", long_text + "对着手机跟练")
        row_unit = unit(scene="对着手机跟练")

        contain = scene_description_score(row_unit, row, PROJECT)
        jaccard = text_overlap(row_unit.scene, row.summary)

        assert contain > jaccard
        assert contain > 0.5

    def test_软边界也守跑步安全阀(self):
        got = prefilter(unit("利益点", "对镜展示身材"), "身材紧致",
                        [profile("run", "户外运动", "女子在户外跑步")],
                        style_of("利益点"), PROJECT)

        assert got.candidates == []


class TestEffectBlocksTeacher:
    """2026-11-26 用户验收：讲效果/体态的文案，老师出镜类不该进候选。"""

    def test_讲效果时老师出镜类不进候选(self):
        candidates = [profile("teacher", "示例老师甲老师单人体式", "在户外边走边练习"),
                      profile("benefit", "利益点", "对镜展示身材")]
        reading = CopyReading(intent="效果展示", categories=("利益点",))

        got = prefilter(unit("利益点", "在户外展示充盈活力"), "体态轻盈，浑身充满活力",
                        candidates, style_of("利益点"), PROJECT, reading=reading)

        assert {item.group for item in got.candidates} == {"利益点"}

    def test_库里只有老师类时兜底不空(self):
        candidates = [profile("teacher", "示例老师甲老师单人体式", "老师演示动作")]
        reading = CopyReading(intent="效果展示", categories=("利益点",))

        got = prefilter(unit("利益点", "在户外展示体态"), "体态轻盈",
                        candidates, style_of("利益点"), PROJECT, reading=reading)

        assert [item.asset_id for item in got.candidates] == ["teacher"]

    def test_文案自己点名老师时不挡(self):
        candidates = [profile("teacher", "示例老师甲老师单人体式", "老师演示动作"),
                      profile("benefit", "利益点", "对镜展示身材")]
        reading = CopyReading(intent="效果展示", categories=("利益点",))

        got = prefilter(unit("利益点", "在户外展示体态"), "老师的体态真轻盈",
                        candidates, style_of("利益点"), PROJECT, reading=reading)

        assert {item.group for item in got.candidates} == {"示例老师甲老师单人体式", "利益点"}


class TestMatchRuleVersion:
    def test_规则版本加一_旧计划缓存会失效(self):
        assert MATCH_RULE_VERSION == "7"


class TestGuideText:
    def test_软边界指导语不再禁止跨大类(self):
        soft = guide_for(PROJECT, style_of("利益点"), "对镜展示身材",
                         "软边界·原片兜底→利益点", None, source_category="利益点")

        assert "不要跨大类挑" not in soft
        assert "分类命中只是加分项" in soft

    def test_hard指导语保持老口径(self):
        hard = guide_for(PROJECT, style_of("利益点"), "对镜展示身材",
                         "按原片思路", None, source_category="利益点")

        assert "不要跨大类挑" in hard

    def test_软边界里文案意图是定类的(self):
        reading = CopyReading(subject="老师本人", intent="跟练方式",
                              categories=("示例老师甲老师单人体式",))
        soft = guide_for(PROJECT, style_of("利益点"), "", "软边界·文案意图→示例老师甲老师单人体式",
                         reading, source_category="素人体式")

        assert "决定目标大类" in soft


class TestMatchConfig:
    def test_match段映射成预筛配置(self):
        assert prefilter_config_of({}).scope_mode == "soft"
        assert prefilter_config_of({"scope_mode": "hard"}).scope_mode == "hard"
        assert prefilter_config_of(None).scope_mode == "soft"

    def test_写坏的值回默认_写错的键报错(self):
        assert prefilter_config_of({"scope_mode": "半软"}).scope_mode == "soft"
        assert prefilter_config_of({"scope_mode": "hard"}).scope_mode == "hard"
        with pytest.raises(ValueError):
            prefilter_config_of({"scope": "soft"})

    def test_口径值两份名单保持一致(self):
        from server.domain.video.retrieval import SCOPE_MODES
        from server.infra.config_defaults import MATCH_SCOPE_MODES

        assert set(MATCH_SCOPE_MODES) == set(SCOPE_MODES)
